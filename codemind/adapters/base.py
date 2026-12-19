"""Language-neutral adapter interface.

The core graph builder drives every adapter through exactly these four calls,
in this order, and never imports a concrete adapter:

    files   = adapter.detect(root)                 # which files are mine?
    parsed  = [adapter.parse(f) for f in files]    # per-file facts, no cross-file knowledge
    graph  <- nodes + edges from every ParsedFile
    graph  <- adapter.resolve(graph, parsed)       # cross-file edges (calls, imports)
    ids     = adapter.entry_points(graph)          # builder sets entry_point=True

Phase 3 adds three optional hooks used by the context engine (never by the
builder): ``parse_trace`` (the language's stack-trace format),
``external_frame`` (is a trace path outside the project?) and ``tokens``
(identifiers and string literals for candidate search).

Contract for every adapter:
  * Read-only: read source bytes only. Never import, execute or evaluate
    analysed code.
  * Deterministic: same input bytes, same output, regardless of file-system order.
  * Honest provenance: ``static`` only when the target is confirmed from syntax
    plus resolved symbols AND exists in the graph; otherwise ``inferred`` or an
    ``external`` node. Never emit ``observed``.
"""

from __future__ import annotations

import stat
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from codemind.core.ir.model import Edge, Graph, Node

# Directories no adapter should descend into. Adapters may add their own.
COMMON_SKIP_DIRS = frozenset(
    {".git", ".hg", ".svn", "node_modules", "build", "dist", ".venv", "venv", "env",
     ".tox", ".nox", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".idea", ".vscode"}
)


@dataclass(frozen=True)
class SourceFile:
    root: Path  # absolute project root
    rel_path: str  # POSIX path relative to root; used in ids and sites

    @property
    def abs_path(self) -> Path:
        return self.root / self.rel_path

    def read_bytes(self) -> bytes:
        return self.abs_path.read_bytes()


@dataclass
class ParsedFile:
    """What one file contributes before cross-file resolution.

    ``nodes``/``edges`` hold everything knowable from the file alone (the file
    node, its definitions, ``contains`` edges). ``refs`` is opaque, adapter-owned
    data (raw imports, call sites, scopes) handed back to ``resolve``.
    """

    file: SourceFile
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    refs: Any = None
    error: str | None = None  # set when the file could not be parsed (still gets a file node)


@dataclass
class Resolution:
    """Output of ``resolve``: new external nodes plus cross-file edges."""

    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)


@dataclass(frozen=True)
class TraceFrame:
    """One frame of a stack trace, exactly as printed (nothing resolved yet)."""

    index: int  # position in the printed trace, 0 = first printed frame
    chain: int  # 0 = final exception; 1, 2, ... = earlier chained exceptions
    raw: str  # the frame's header line, stripped
    file: str | None  # path exactly as written in the trace
    line: int | None
    function: str | None  # e.g. "create_folder", "<module>", "<lambda>"
    code: str | None = None  # source line printed under the header, if any
    # Language-neutral reading of ``function``, set by the adapter:
    #   "function"  a named function or method
    #   "module"    top-level code of the file (Python: "<module>")
    #   "anonymous" code with no definition node of its own (Python: "<lambda>", "<listcomp>", ...)
    #   "unknown"   the trace gave no function name
    scope: str = "function"


@dataclass(frozen=True)
class ParsedTrace:
    """A parsed stack trace. ``frames`` may be empty when only an exception line was given."""

    language: str
    frames: tuple[TraceFrame, ...]  # printed order, all chains, earliest chain first
    exception_type: str | None  # of the final exception
    exception_message: str | None
    chained: tuple[tuple[str | None, str | None], ...] = ()  # (type, message) of earlier chains, outermost first


@dataclass(frozen=True)
class Token:
    """An identifier or string literal, for deterministic text search.

    For template strings (f-strings) each placeholder is replaced by ``PLACEHOLDER``.
    """

    kind: str  # "identifier" | "string"
    text: str
    line: int


PLACEHOLDER = "\u0000"


class LanguageAdapter(ABC):
    #: Lower-case language tag used in node ids and ``language`` fields.
    language: str

    # -- Phase 3: context-engine hooks (optional; safe defaults) ------------

    def parse_trace(self, text: str) -> ParsedTrace | None:
        """Parse this language's stack-trace format. Return None if ``text`` is not one.

        Must never raise on malformed input.
        """
        return None

    def external_frame(self, path: str, root: Path) -> str | None:
        """Why a trace path lies outside the project ("stdlib", "site-packages",
        "virtualenv", "frozen", "generated"), or None if it may be project code."""
        return None

    def tokens(self, file: SourceFile) -> list[Token]:
        """Identifiers and string literals in ``file``, sorted by (line, kind, text)."""
        return []

    @abstractmethod
    def detect(self, root: Path) -> list[SourceFile]:
        """Return this language's source files under ``root``, sorted by rel_path.

        An empty list means the language is not present.
        """

    @abstractmethod
    def parse(self, file: SourceFile) -> ParsedFile:
        """Extract nodes, intra-file edges and unresolved references from one file.

        Must not raise on bad source: return a ParsedFile with ``error`` set.
        """

    @abstractmethod
    def resolve(self, graph: Graph, parsed: list[ParsedFile]) -> Resolution:
        """Resolve references across files into calls/imports edges.

        ``graph`` already holds every node from every ``parse`` call; it is
        read-only here. Edges may only point at nodes in ``graph`` or in
        ``Resolution.nodes``.
        """

    @abstractmethod
    def entry_points(self, graph: Graph) -> dict[str, str]:
        """Return ``{node_id: reason}`` for entry points (e.g. 'main_block', 'test')."""


_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _is_link(p: Path) -> bool:
    """Symlinks and Windows junctions/reparse points (is_symlink misses junctions)."""
    try:
        st = p.lstat()
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def walk_files(
    root: Path,
    suffixes: Iterable[str],
    skip_dirs: Iterable[str] = (),
    skip_dir: Callable[[Path], bool] | None = None,
) -> Iterator[SourceFile]:
    """Yield files under ``root`` with the given suffixes, skipping ignored dirs.

    ``skip_dir`` lets an adapter veto extra directories (e.g. by marker file).
    Shared, language-neutral helper; output is sorted for determinism. Symlinked
    directories are not followed.
    """
    root = root.resolve()
    skip = COMMON_SKIP_DIRS | set(skip_dirs)
    suffixes = tuple(suffixes)
    found: list[str] = []
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for p in entries:
            if _is_link(p):
                continue
            if p.is_dir():
                if (
                    p.name not in skip
                    and not p.name.endswith(".egg-info")
                    and not (skip_dir and skip_dir(p))
                ):
                    stack.append(p)
            elif p.suffix in suffixes:
                found.append(p.relative_to(root).as_posix())
    for rel in sorted(found):
        yield SourceFile(root=root, rel_path=rel)
