"""Graph freshness: what the graph was built from, and which files changed since.

The analysis manifest records the sha256 of every analysed file. It lives next to
graph.json (never inside the graph, so Phase 1 output is unchanged). Each file is
hashed before and after the build; a file whose bytes changed during the build is
stale from the start.

Language-neutral: the file list comes from the adapters' ``detect``.
"""

from __future__ import annotations

import hashlib
import time
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from codemind.adapters.base import COMMON_SKIP_DIRS, LanguageAdapter, _is_link
from codemind.core.graph.builder import BuildReport, build_graph
from codemind.core.ir.model import Graph

MANIFEST_VERSION = "0.1"


def _sha(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def revision_of(files: dict[str, str | None]) -> str:
    from codemind import __version__ as version  # noqa: PLC0415

    h = hashlib.sha256(f"codemind {version}\n".encode())
    for rel in sorted(files):
        h.update(f"{rel}\0{files[rel] or '-'}\n".encode())
    return "g-" + h.hexdigest()[:12]


def analysed_files(root: Path, adapters: Iterable[LanguageAdapter]) -> list[str]:
    out: set[str] = set()
    for a in adapters:
        out.update(f.rel_path for f in a.detect(root))
    return sorted(out)


def build_with_manifest(root: Path, adapters: list[LanguageAdapter]) -> tuple[Graph, BuildReport, dict]:
    """Phase 1 build_graph, unchanged, plus a manifest of the bytes it read."""
    root = root.resolve()
    before = {rel: _sha(root / rel) for rel in analysed_files(root, adapters)}
    graph, report = build_graph(root, adapters)
    after = {rel: _sha(root / rel) for rel in analysed_files(root, adapters)}
    changed = sorted(rel for rel in set(before) | set(after) if before.get(rel) != after.get(rel))
    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "revision": revision_of(before),
        "analysed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": before,
        "modified_during_analysis": changed,
    }
    return graph, report, manifest


def manifest_path_for(graph_path: Path) -> Path:
    return graph_path.with_name(graph_path.stem + ".manifest.json")


def write_manifest(graph_path: Path, manifest: dict) -> Path:
    p = manifest_path_for(graph_path)
    p.write_text(json.dumps(manifest, sort_keys=True, indent=1), encoding="utf-8")
    return p


def manifest_from_disk(root: Path, adapters: list[LanguageAdapter]) -> dict:
    """Fallback when a graph comes without a manifest: hash the files as they are now."""
    files = {rel: _sha(root / rel) for rel in analysed_files(root, adapters)}
    return {"manifest_version": MANIFEST_VERSION, "revision": revision_of(files),
            "analysed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "files": files, "modified_during_analysis": [], "reconstructed": True}


class Freshness:
    """Compare files on disk with the manifest. Hashes are cached by (mtime_ns, size)."""

    def __init__(self, root: Path, manifest: dict, adapters: list[LanguageAdapter]):
        self.root = Path(root)
        self.manifest = manifest
        self.adapters = adapters
        self._cache: dict[str, tuple[tuple[int, int] | None, str | None]] = {}
        self._claimed: tuple[float, set[str]] | None = None

    CLAIMED_TTL_S = 2.0

    def claimed(self) -> set[str]:
        """Files some adapter would analyse right now (adapter detect(), cached for a moment)."""
        now = time.monotonic()
        if self._claimed is None or now - self._claimed[0] > self.CLAIMED_TTL_S:
            self._claimed = (now, set(analysed_files(self.root, self.adapters)))
        return self._claimed[1]

    def analysed(self, rel: str) -> bool:
        """True if ``rel`` was analysed, or would be by a refresh (an adapter claims it)."""
        return rel in self.manifest["files"] or rel in self.claimed()

    @property
    def revision(self) -> str:
        return self.manifest["revision"]

    @property
    def analysed_at(self) -> str:
        return self.manifest["analysed_at"]

    def current_sha(self, rel: str) -> str | None:
        p = self.root / rel
        try:
            st = p.stat()
            key: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
        except OSError:
            key = None
        hit = self._cache.get(rel)
        if hit is not None and hit[0] == key and key is not None:
            return hit[1]
        sha = _sha(p) if key is not None else None
        self._cache[rel] = (key, sha)
        return sha

    def status(self, rel: str) -> str | None:
        """None if fresh; else modified | deleted | modified_during_analysis | added_since_analysis."""
        files = self.manifest["files"]
        if rel not in files:
            # Only files an adapter claims can be "added"; other files are simply not analysed.
            return "added_since_analysis" if rel in self.claimed() and self.current_sha(rel) is not None else None
        if rel in self.manifest.get("modified_during_analysis", ()):
            return "modified_during_analysis"
        cur = self.current_sha(rel)
        if cur is None:
            return "deleted"
        return None if cur == files[rel] else "modified"

    def stale(self, paths: Iterable[str]) -> list[dict]:
        out = []
        for rel in sorted(set(p for p in paths if p)):
            reason = self.status(rel)
            if reason:
                out.append({"path": rel, "reason": reason})
        return out

    def stale_set(self, paths: Iterable[str]) -> set[str]:
        return {s["path"] for s in self.stale(paths)}

    def added_since_analysis(self) -> list[str]:
        now = analysed_files(self.root, self.adapters)
        return [rel for rel in now if rel not in self.manifest["files"]]

    def block(self, paths: Iterable[str]) -> dict:
        stale = self.stale(paths)
        out: dict = {"graph_revision": self.revision, "stale_files": stale}
        if stale:
            out["note"] = ("Graph facts for these files may be out of date. "
                           "Read them with your own tools, or call refresh_graph.")
        return out


def files_not_analysed(root: Path, analysed: Iterable[str]) -> dict:
    """Project files no adapter claims, counted by extension (language-neutral walk).

    Uses the same skipped directories as the adapters (COMMON_SKIP_DIRS, hidden
    directories, *.egg-info, __pycache__), and never follows links.
    """
    root = Path(root).resolve()
    claimed = set(analysed)
    by_ext: dict[str, int] = {}
    count = 0
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for ent in entries:
            p = Path(ent.path)
            if _is_link(p):
                continue
            if ent.is_dir(follow_symlinks=False):
                name = ent.name
                if name in COMMON_SKIP_DIRS or name.startswith(".") or name.endswith(".egg-info") \
                        or name in ("__pycache__", "site-packages"):
                    continue
                stack.append(p)
            elif ent.is_file(follow_symlinks=False):
                if ent.name.startswith("."):
                    continue
                rel = p.relative_to(root).as_posix()
                if rel in claimed:
                    continue
                ext = p.suffix.lower() or "(none)"
                by_ext[ext] = by_ext.get(ext, 0) + 1
                count += 1
    return {"count": count, "by_extension": dict(sorted(by_ext.items()))}
