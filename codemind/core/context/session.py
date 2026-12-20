"""Per-session retrieval log and the edit-readiness check.

A session records everything given out: slice items and every retrieval. Text
that was actually served counts as *coverage* (file, line interval, file hash
at the time). Signatures and references alone never count.

``check_edit_readiness`` is ready only when the complete function, the import
statements it uses and the module variables it uses are all covered in this
session, by fresh text (the file has not changed since it was served).
"""

from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from codemind.core.context.index import GraphIndex
from codemind.core.context.retrieval import requirements

SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_SESSIONS = 32


class SessionError(ValueError):
    pass


@dataclass
class Session:
    id: str
    entries: list[dict] = field(default_factory=list)
    coverage: dict[str, list[tuple[int, int, str]]] = field(default_factory=dict)  # rel -> (start, end, sha256)

    def log(self, op: str, node: str | None = None, ref: dict | None = None, sha256: str | None = None,
            covers: bool = False) -> None:
        self.entries.append({"seq": len(self.entries) + 1, "op": op, "node": node, "ref": ref,
                             "sha256": sha256 if covers else None, "covers_text": covers})
        if covers and ref and sha256:
            self.coverage.setdefault(ref["file"], []).append((ref["start"], ref["end"], sha256))

    def status(self, r: dict, current_sha: str | None) -> str:
        """covered | stale | missing, for every line of ``r``."""
        spans = self.coverage.get(r["file"], [])
        fresh = [(s, e) for s, e, sha in spans if sha == current_sha]
        if _covers(fresh, r["start"], r["end"]):
            return "covered"
        if _covers([(s, e) for s, e, _ in spans], r["start"], r["end"]):
            return "stale"
        return "missing"

    def to_json(self) -> dict[str, Any]:
        return {"session": self.id, "entries": list(self.entries)}


def _covers(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    need = start
    for s, e in sorted(spans):
        if s > need:
            break
        need = max(need, e + 1)
        if need > end:
            return True
    return need > end


class Sessions:
    """In-memory sessions, least recently used evicted beyond ``MAX_SESSIONS``."""

    def __init__(self, limit: int = MAX_SESSIONS):
        self.limit = limit
        self._s: OrderedDict[str, Session] = OrderedDict()

    def get(self, sid: str | None, create: bool = True) -> Session | None:
        if sid is None:
            return None
        if not isinstance(sid, str) or not SESSION_ID.match(sid):
            raise SessionError("'session' must match ^[A-Za-z0-9_-]{1,64}$")
        s = self._s.get(sid)
        if s is None:
            if not create:
                return None
            s = self._s[sid] = Session(sid)
            while len(self._s) > self.limit:
                self._s.popitem(last=False)
        self._s.move_to_end(sid)
        return s


def check_edit_readiness(index: GraphIndex, session: Session | None, nid: str) -> dict[str, Any]:
    req = requirements(index, nid)
    required = [{"what": "function", "node": nid, "ref": req["function"]}]
    required += [{"what": "import", "node": None, "ref": i["ref"], "targets": i["targets"], "used_by": i["used_by"]}
                 for i in req["imports"]]
    required += [{"what": "constant", "node": c["node"], "ref": c["ref"], "used_by": c["used_by"]}
                 for c in req["constants"]]
    shas: dict[str, str | None] = {}
    missing, stale = [], []
    for r in required:
        rel = r["ref"]["file"]
        if rel not in shas:
            shas[rel] = index.file_sha256(rel)
        st = session.status(r["ref"], shas[rel]) if session else "missing"
        if st == "missing":
            missing.append(r)
        elif st == "stale":
            stale.append(r)
    return {"node": nid, "session": session.id if session else None, "ready": not missing and not stale,
            "required": required, "missing": missing, "stale": stale}
