"""Step 3: run the target, capture the crash, slice the error lineage.

Flow:
  1. subprocess.run(["python", "main.py"], cwd=repo) and capture stderr.
  2. Parse the traceback into ordered frames (outermost -> crash).
  3. Map each frame to a static-graph node (``file.py:func``) and keep only
     the frames that correspond to real functions in the graph. That alone
     drops noise like ``<module>`` and any unrelated helpers.
  4. Keep the crash node plus up to ``max_hops`` callers above it, and confirm
     each hop is a real edge in the static call graph.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import networkx as nx

# Matches: '  File "C:\\...\\db.py", line 6, in fetch_profile'
_FRAME_RE = re.compile(r'File "(?P<file>.+?)", line (?P<line>\d+), in (?P<func>.+)')


@dataclass
class Frame:
    file: str          # basename, e.g. "db.py"
    line: int
    func: str          # e.g. "fetch_profile" or "<module>"

    @property
    def node_id(self) -> str:
        return f"{self.file}:{self.func}"


@dataclass
class Hop:
    frame: Frame
    confirmed_by_graph: bool   # is caller->this a real static edge?


@dataclass
class TraceResult:
    ran: bool                  # did the target actually crash?
    stderr: str
    error: str                 # final exception line, e.g. "TypeError: ..."
    frames: list[Frame]        # every parsed frame, outermost-first
    lineage: list[Hop]         # sliced crash path, outermost-first

    @property
    def crash_node(self) -> str | None:
        return self.lineage[-1].frame.node_id if self.lineage else None


def run_target(repo_path: str | Path, entry: str = "main.py") -> subprocess.CompletedProcess:
    """Execute the target's entry point and capture stdout/stderr."""
    repo = Path(repo_path)
    return subprocess.run(
        [sys.executable, entry],
        cwd=repo,
        capture_output=True,
        text=True,
    )


def parse_traceback(stderr: str) -> tuple[list[Frame], str]:
    """Return (frames outermost-first, final exception line)."""
    frames = [
        Frame(file=Path(m.group("file")).name,
              line=int(m.group("line")),
              func=m.group("func").strip())
        for m in _FRAME_RE.finditer(stderr)
    ]
    # The exception summary is the last non-empty, non-indented line.
    error = ""
    for line in reversed(stderr.splitlines()):
        if line.strip() and not line.startswith((" ", "\t")):
            error = line.strip()
            break
    return frames, error


def build_lineage(frames: list[Frame], graph: nx.DiGraph, max_hops: int = 3) -> list[Hop]:
    """Keep frames that exist as graph nodes, then crash + up to max_hops callers."""
    matched = [f for f in frames if f.node_id in graph]
    sliced = matched[-(max_hops + 1):]  # crash node + up to max_hops ancestors
    hops: list[Hop] = []
    for i, frame in enumerate(sliced):
        if i == 0:
            confirmed = False  # top of the slice has no caller in-slice
        else:
            prev = sliced[i - 1]
            confirmed = graph.has_edge(prev.node_id, frame.node_id)
        hops.append(Hop(frame=frame, confirmed_by_graph=confirmed))
    return hops


def trace(repo_path: str | Path, graph: nx.DiGraph, entry: str = "main.py",
          max_hops: int = 3) -> TraceResult:
    """Run the target and return the sliced crash lineage."""
    proc = run_target(repo_path, entry)
    stderr = proc.stderr or ""
    frames, error = parse_traceback(stderr)
    lineage = build_lineage(frames, graph, max_hops)
    return TraceResult(
        ran=proc.returncode != 0 and bool(frames),
        stderr=stderr,
        error=error,
        frames=frames,
        lineage=lineage,
    )
