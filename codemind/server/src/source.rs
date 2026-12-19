//! Safe, read-only access to project files.
//!
//! A path is served only if, after resolving every symlink/junction, it is a
//! regular UTF-8 text file inside the canonical project root, and no path
//! segment is hidden (`.git`, `.env`, ...) or an ignored directory.

use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};

use serde::Serialize;

pub const MAX_SOURCE_BYTES: u64 = 2 * 1024 * 1024;
const MAX_LISTED_FILES: usize = 50_000;
const BINARY_SNIFF_BYTES: usize = 8192;

/// Directory names never served or listed (mirrors the analyzer's skip list).
pub const IGNORED_DIRS: &[&str] = &[
    "node_modules", "build", "dist", "venv", "env", "__pycache__", "site-packages", "target",
];

#[derive(Debug, PartialEq, Eq)]
pub enum SourceError {
    BadRequest(String),
    Forbidden(String),
    NotFound(String),
    TooLarge(String),
    Unsupported(String),
}

fn ignored_segment(seg: &str) -> bool {
    seg.starts_with('.') || IGNORED_DIRS.contains(&seg) || seg.ends_with(".egg-info")
}

/// Validate a client-supplied relative path and resolve it inside `root` (canonical).
pub fn resolve(root: &Path, rel: &str) -> Result<PathBuf, SourceError> {
    if rel.is_empty() {
        return Err(SourceError::BadRequest("missing 'path' parameter".into()));
    }
    if rel.contains('\0') {
        return Err(SourceError::BadRequest("path contains a NUL byte".into()));
    }
    let norm = rel.replace('\\', "/");
    if norm.starts_with('/') || norm.contains(':') {
        return Err(SourceError::Forbidden(format!("absolute paths are not allowed: {rel}")));
    }
    let mut segments = Vec::new();
    for seg in norm.split('/') {
        match seg {
            "" | "." => continue,
            ".." => return Err(SourceError::Forbidden(format!("path traversal is not allowed: {rel}"))),
            s if ignored_segment(s) => {
                return Err(SourceError::Forbidden(format!("hidden or ignored path is not served: {rel}")))
            }
            s => segments.push(s),
        }
    }
    if segments.is_empty() {
        return Err(SourceError::BadRequest("path names no file".into()));
    }
    let joined = segments.iter().fold(root.to_path_buf(), |p, s| p.join(s));
    let canon = match fs::canonicalize(&joined) {
        Ok(c) => c,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            return Err(SourceError::NotFound(format!("no such file: {rel}")))
        }
        Err(e) => return Err(SourceError::Forbidden(format!("cannot resolve {rel}: {e}"))),
    };
    let Ok(inside) = canon.strip_prefix(root) else {
        return Err(SourceError::Forbidden(format!("path resolves outside the project root: {rel}")));
    };
    // A symlink inside the root may still point at a hidden/ignored location.
    if inside.components().any(|c| ignored_segment(&c.as_os_str().to_string_lossy())) {
        return Err(SourceError::Forbidden(format!("path resolves to a hidden or ignored location: {rel}")));
    }
    Ok(canon)
}

#[derive(Debug, Serialize)]
pub struct SourceText {
    pub path: String,
    pub total_lines: usize,
    pub start: usize,
    pub end: usize,
    pub text: String,
}

/// Read a validated file and optionally slice lines `start..=end` (1-based).
pub fn read_text(abs: &Path, rel: &str, start: Option<usize>, end: Option<usize>) -> Result<SourceText, SourceError> {
    let meta = fs::metadata(abs).map_err(|e| SourceError::NotFound(format!("{rel}: {e}")))?;
    if !meta.is_file() {
        return Err(SourceError::BadRequest(format!("not a regular file: {rel}")));
    }
    if meta.len() > MAX_SOURCE_BYTES {
        return Err(SourceError::TooLarge(format!("{rel} is {} bytes; limit is {MAX_SOURCE_BYTES}", meta.len())));
    }
    let mut bytes = Vec::with_capacity(meta.len() as usize);
    fs::File::open(abs)
        .and_then(|mut f| f.read_to_end(&mut bytes))
        .map_err(|e| SourceError::NotFound(format!("{rel}: {e}")))?;
    if bytes[..bytes.len().min(BINARY_SNIFF_BYTES)].contains(&0) {
        return Err(SourceError::Unsupported(format!("{rel} looks like a binary file")));
    }
    let text = String::from_utf8(bytes).map_err(|_| SourceError::Unsupported(format!("{rel} is not UTF-8 text")))?;
    let text = text.strip_prefix('\u{feff}').map(str::to_owned).unwrap_or(text);
    let lines: Vec<&str> = text.lines().collect();
    let total = lines.len();
    let s = start.unwrap_or(1);
    let e = end.unwrap_or(total.max(1)).min(total.max(1));
    if s == 0 || (end.is_some() && end.unwrap() < s) {
        return Err(SourceError::BadRequest(format!("invalid line range {s}..{}", end.unwrap_or(0))));
    }
    if total > 0 && s > total {
        return Err(SourceError::BadRequest(format!("start line {s} is past the end of the file ({total} lines)")));
    }
    let body = if start.is_none() && end.is_none() {
        text.clone()
    } else if total == 0 {
        String::new()
    } else {
        lines[s - 1..e].join("\n")
    };
    Ok(SourceText { path: rel.to_string(), total_lines: total, start: if total == 0 { 0 } else { s }, end: if total == 0 { 0 } else { e }, text: body })
}

#[derive(Debug, Serialize)]
pub struct FileEntry {
    pub path: String,
    pub size: u64,
}

/// All non-hidden, non-ignored regular files under `root` (symlinks not followed).
pub fn list_files(root: &Path) -> (Vec<FileEntry>, bool) {
    let mut out = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    let mut truncated = false;
    while let Some(dir) = stack.pop() {
        let Ok(entries) = fs::read_dir(&dir) else { continue };
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if ignored_segment(&name) {
                continue;
            }
            let Ok(meta) = fs::symlink_metadata(entry.path()) else { continue };
            if meta.file_type().is_symlink() || is_reparse_point(&meta) {
                continue;
            }
            if meta.is_dir() {
                stack.push(entry.path());
            } else if meta.is_file() {
                if out.len() >= MAX_LISTED_FILES {
                    truncated = true;
                    continue;
                }
                let rel = entry.path().strip_prefix(root).map(|p| p.to_string_lossy().replace('\\', "/")).unwrap_or(name);
                out.push(FileEntry { path: rel, size: meta.len() });
            }
        }
    }
    out.sort_by(|a, b| a.path.cmp(&b.path));
    (out, truncated)
}

#[cfg(windows)]
fn is_reparse_point(meta: &fs::Metadata) -> bool {
    use std::os::windows::fs::MetadataExt;
    meta.file_attributes() & 0x400 != 0 // FILE_ATTRIBUTE_REPARSE_POINT (junctions)
}

#[cfg(not(windows))]
fn is_reparse_point(_meta: &fs::Metadata) -> bool {
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    fn setup() -> (tempfile::TempDir, PathBuf) {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join("proj");
        fs::create_dir_all(root.join("pkg")).unwrap();
        fs::create_dir_all(root.join(".git")).unwrap();
        fs::write(root.join("pkg/a.py"), "line1\nline2\nline3\n").unwrap();
        fs::write(root.join(".env"), "SECRET=1").unwrap();
        fs::write(root.join("bin.dat"), [0u8, 1, 2, 3]).unwrap();
        fs::write(root.join("latin1.txt"), [0xE9u8, 0x41]).unwrap();
        fs::write(dir.path().join("outside.py"), "secret").unwrap();
        let canon = fs::canonicalize(&root).unwrap();
        (dir, canon)
    }

    #[test]
    fn valid_paths_resolve() {
        let (_d, root) = setup();
        let p = resolve(&root, "pkg/a.py").unwrap();
        let t = read_text(&p, "pkg/a.py", Some(2), Some(3)).unwrap();
        assert_eq!((t.total_lines, t.start, t.end, t.text.as_str()), (3, 2, 3, "line2\nline3"));
        assert!(resolve(&root, "pkg\\a.py").is_ok());
        assert!(resolve(&root, "./pkg/a.py").is_ok());
    }

    #[test]
    fn traversal_and_hidden_are_forbidden() {
        let (_d, root) = setup();
        for bad in ["../outside.py", "pkg/../../outside.py", "/etc/passwd", "C:/Windows/win.ini", ".env", ".git/config", "node_modules/x.js"] {
            assert!(matches!(resolve(&root, bad), Err(SourceError::Forbidden(_))), "{bad}");
        }
        assert!(matches!(resolve(&root, ""), Err(SourceError::BadRequest(_))));
        assert!(matches!(resolve(&root, "missing.py"), Err(SourceError::NotFound(_))));
    }

    #[test]
    fn binary_and_non_utf8_rejected() {
        let (_d, root) = setup();
        let p = resolve(&root, "bin.dat").unwrap();
        assert!(matches!(read_text(&p, "bin.dat", None, None), Err(SourceError::Unsupported(_))));
        let p = resolve(&root, "latin1.txt").unwrap();
        assert!(matches!(read_text(&p, "latin1.txt", None, None), Err(SourceError::Unsupported(_))));
    }

    #[test]
    fn bad_ranges_rejected() {
        let (_d, root) = setup();
        let p = resolve(&root, "pkg/a.py").unwrap();
        assert!(matches!(read_text(&p, "pkg/a.py", Some(0), None), Err(SourceError::BadRequest(_))));
        assert!(matches!(read_text(&p, "pkg/a.py", Some(3), Some(2)), Err(SourceError::BadRequest(_))));
        assert!(matches!(read_text(&p, "pkg/a.py", Some(9), None), Err(SourceError::BadRequest(_))));
        assert_eq!(read_text(&p, "pkg/a.py", Some(2), Some(99)).unwrap().end, 3);
    }

    #[test]
    fn listing_skips_hidden() {
        let (_d, root) = setup();
        let (files, truncated) = list_files(&root);
        let paths: Vec<_> = files.iter().map(|f| f.path.as_str()).collect();
        assert_eq!(paths, vec!["bin.dat", "latin1.txt", "pkg/a.py"]);
        assert!(!truncated);
    }
}
