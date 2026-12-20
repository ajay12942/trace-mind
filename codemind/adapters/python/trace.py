"""Python traceback parsing and external-frame classification.

Pure text processing: nothing here imports, runs or inspects analysed code.

Handles:
  * ``Traceback (most recent call last):`` blocks, with or without a log prefix
  * ``File "...", line N, in func`` headers (``, in func`` optional, as in SyntaxError)
  * the printed source line, 3.11+ ``~~~^^^`` marker lines, ``[Previous line repeated N more times]``
  * chained exceptions ("During handling of the above exception..." /
    "The above exception was the direct cause...")
  * ``ExcType: message`` with dotted types and multi-line messages
  * ExceptionGroup tracebacks (``| `` / ``+-`` prefixes): frames flattened in printed order
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from codemind.adapters.base import ParsedTrace, TraceFrame

LANG = "python"

_HEADER = re.compile(r"(?:Exception Group )?Traceback \(most recent call last\):")
_FRAME = re.compile(r'File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>.+?))?\s*$')
_CARETS = re.compile(r"^[\s~^\-+]*\^[\s~^\-+]*$|^[\s~]+$")
_REPEATED = re.compile(r"^\[Previous line repeated \d+ more times?\]$")
_CHAIN = re.compile(
    r"^(During handling of the above exception, another exception occurred:"
    r"|The above exception was the direct cause of the following exception:)$"
)
_EXC_NAME = r"[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*"
_EXC_LINE = re.compile(rf"^(?P<type>{_EXC_NAME})(?::\s?(?P<msg>.*))?$")
_EXC_SUFFIX = re.compile(r"(Error|Exception|Warning|Interrupt|Exit|Iteration|Group|Fault)$")
_GROUP_SEPARATOR = re.compile(r"^\s*\+?-[-+ ]*\d*[- ]*\+?-*$|^\s*\+-+.*-+$")


def _strip_group(line: str) -> str:
    """Remove ExceptionGroup gutter characters (``  | `` and ``+-+---- 1 ----``)."""
    out = line
    for _ in range(8):  # nested groups add one gutter per level
        m = re.match(r"^(\s*)\| ?", out)
        if not m:
            break
        out = m.group(1) + out[m.end():]
    return out


def _is_exception_line(text: str, strict: bool) -> re.Match | None:
    m = _EXC_LINE.match(text)
    if not m:
        return None
    if m.group("msg") is None or strict:
        # Bare "KeyboardInterrupt", or a lone line outside any traceback: insist on a conventional name.
        last = m.group("type").rsplit(".", 1)[-1]
        if not _EXC_SUFFIX.search(last) and last not in ("StopIteration", "SystemExit", "KeyboardInterrupt"):
            return None
    return m


_ANONYMOUS = {"<lambda>", "<listcomp>", "<dictcomp>", "<setcomp>", "<genexpr>"}


def _scope(func: str | None) -> str:
    if not func:
        return "unknown"
    if func == "<module>":
        return "module"
    if func in _ANONYMOUS:
        return "anonymous"
    return "function"


class _Chain:
    def __init__(self) -> None:
        self.frames: list[dict] = []
        self.exc_type: str | None = None
        self.exc_lines: list[str] = []
        self.has_header = False


def parse_trace(text: str) -> ParsedTrace | None:
    try:
        return _parse(text)
    except Exception:  # never raise on malformed input
        return None


def _parse(text: str) -> ParsedTrace | None:
    lines = [_strip_group(l.rstrip("\r")) for l in text.splitlines()]
    chains: list[_Chain] = []
    cur = _Chain()
    last_frame: dict | None = None
    frame_indent = 0
    collecting_msg = False

    def close() -> None:
        nonlocal cur
        if cur.frames or cur.exc_type or cur.has_header:
            chains.append(cur)
        cur = _Chain()

    for line in lines:
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if _HEADER.search(line):
            if cur.frames or cur.exc_type:
                close()
            cur.has_header = True
            last_frame, collecting_msg = None, False
            continue
        m = _FRAME.search(line)
        if m:
            if cur.exc_type is not None:  # frames after an exception line start a new (header-less) chain
                close()
            last_frame = {
                "raw": stripped, "file": m.group("file"), "line": int(m.group("line")),
                "function": (m.group("func") or "").strip() or None, "code": None,
            }
            frame_indent = indent
            cur.frames.append(last_frame)
            collecting_msg = False
            continue
        if not stripped:
            if collecting_msg:
                collecting_msg = False
            continue
        if _CHAIN.match(stripped):
            close()
            last_frame, collecting_msg = None, False
            continue
        if _REPEATED.match(stripped) or _CARETS.match(line) or _GROUP_SEPARATOR.match(stripped):
            continue
        if collecting_msg:
            cur.exc_lines.append(stripped)
            continue
        if last_frame is not None and last_frame["code"] is None and indent > frame_indent:
            last_frame["code"] = stripped
            continue
        if (cur.frames or cur.has_header) and cur.exc_type is None and indent <= frame_indent:
            em = _is_exception_line(stripped, strict=False)
            if em:
                cur.exc_type = em.group("type")
                msg = em.group("msg")
                cur.exc_lines = [msg] if msg is not None else []
                collecting_msg = True
                last_frame = None
                continue
    close()

    if not any(c.frames or c.has_header for c in chains):
        # No traceback at all: accept a lone "ExcType: message" as an exception without frames.
        non_empty = [l.strip() for l in lines if l.strip()]
        if not non_empty:
            return None
        em = _is_exception_line(non_empty[0], strict=True)
        if not em:
            return None
        msg_lines = ([em.group("msg")] if em.group("msg") is not None else []) + non_empty[1:]
        return ParsedTrace(LANG, (), em.group("type"), "\n".join(msg_lines).strip() or None, ())

    chains = [c for c in chains if c.frames or c.exc_type or c.has_header]
    n = len(chains)
    frames: list[TraceFrame] = []
    for ci, c in enumerate(chains):
        for f in c.frames:
            frames.append(TraceFrame(len(frames), n - 1 - ci, f["raw"], f["file"], f["line"], f["function"], f["code"],
                                     _scope(f["function"])))
    final = chains[-1]

    def msg(c: _Chain) -> str | None:
        return "\n".join(c.exc_lines).strip() or None

    return ParsedTrace(
        LANG, tuple(frames), final.exc_type, msg(final),
        tuple((c.exc_type, msg(c)) for c in chains[:-1]),
    )


# --------------------------------------------------------------------------- external frames

_VENV_DIRS = {".venv", "venv", "env", ".env", ".tox", ".nox", "virtualenv", ".virtualenvs"}
_STDLIB = re.compile(r"/lib/python\d+(\.\d+)?t?/|/lib/pypy\d*(\.\d+)?/|^[a-z]:/python\d*/lib/|/python\d*/lib/", re.I)


def _norm(path: str) -> str:
    return path.replace("\\", "/")


def _is_windows_path(path: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:/", path)) or path.startswith("//")


def external_frame(path: str, root: Path) -> str | None:
    p = path.strip()
    if p.startswith("<") and p.endswith(">"):
        return "frozen" if "frozen" in p else "generated"
    norm = _norm(p)
    fold = _is_windows_path(norm) or os.name == "nt"
    segs = [s.lower() if fold else s for s in norm.split("/") if s]
    if "site-packages" in segs or "dist-packages" in segs:
        return "site-packages"
    root_s = _norm(str(root)).rstrip("/")
    cmp_path, cmp_root = (norm.lower(), root_s.lower()) if fold else (norm, root_s)
    inside = cmp_path.startswith(cmp_root + "/")
    rel_segs = [s for s in (norm[len(root_s) + 1:] if inside else norm).split("/") if s]
    if any((s.lower() if fold else s) in _VENV_DIRS for s in rel_segs[:-1]):
        return "virtualenv"
    if inside:
        # A virtualenv inside the project without a conventional name: look for pyvenv.cfg (a stat, nothing more).
        d = root
        for s in rel_segs[:-1]:
            d = d / s
            try:
                if (d / "pyvenv.cfg").is_file():
                    return "virtualenv"
            except OSError:
                break
        return None
    if norm.startswith("/") or _is_windows_path(norm):
        if _STDLIB.search(norm):
            return "stdlib"
    return None
