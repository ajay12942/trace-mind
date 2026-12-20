"""ContextEngine: one object behind the CLI, the workspace server's worker and the tests.

Every call is read-only. Calls that give out source text log it to the
session (when one is given), which is what ``readiness`` checks.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from codemind.adapters.base import LanguageAdapter
from codemind.core.context import retrieval
from codemind.core.context.index import GraphIndex
from codemind.core.context.mapping import MappingError, map_error
from codemind.core.context.retrieval import RetrievalError
from codemind.core.context.session import SessionError, Sessions, check_edit_readiness
from codemind.core.context.slice import SliceError, slice_for

STATUS = {"bad_request": 400, "forbidden": 403, "not_found": 404, "too_large": 413, "not_text": 415}
TEXT_ITEMS = ("error_location", "constant", "import")  # slice items whose text is handed out


class ContextEngine:
    def __init__(self, doc: dict, adapters: Iterable[LanguageAdapter]):
        self.index = GraphIndex(doc, adapters)
        self.sessions = Sessions()

    @classmethod
    def from_graph_file(cls, path: Path, adapters: Iterable[LanguageAdapter]) -> "ContextEngine":
        import json

        return cls(json.loads(Path(path).read_text("utf-8")), adapters)

    # -- operations

    def map_error(self, text: str | None = None, node: str | None = None) -> dict:
        return map_error(self.index, text=text, node=node)

    def slice(self, session: str | None = None, text: str | None = None, node: str | None = None,
              mapping: dict | None = None, **budget) -> dict:
        s = self.sessions.get(session)
        out = slice_for(self.index, text=text, node=node, mapping=mapping, **budget)
        if s is not None:
            for it in out["items"]:
                covers = it["kind"] in TEXT_ITEMS
                sha = self.index.file_sha256(it["ref"]["file"]) if covers else None
                s.log("slice", it["node"], it["ref"], sha, covers)
        return out

    def function(self, node: str, session: str | None = None) -> dict:
        s = self.sessions.get(session)
        out = retrieval.get_function(self.index, node)
        if s is not None:
            s.log("function", node, out["ref"], out["sha256"], True)
            for imp in out["imports"]:
                s.log("function.import", node, imp["ref"], imp["sha256"], True)
            for c in out["constants"]:
                s.log("function.constant", c["node"], c["ref"], c["sha256"], True)
        return out

    def _neighbours(self, op: str, node: str, session: str | None) -> dict:
        s = self.sessions.get(session)
        out = getattr(retrieval, f"get_{op}")(self.index, node)
        if s is not None:
            s.log(op, node)
        return out

    def callers(self, node: str, session: str | None = None) -> dict:
        return self._neighbours("callers", node, session)

    def callees(self, node: str, session: str | None = None) -> dict:
        return self._neighbours("callees", node, session)

    def related(self, node: str, session: str | None = None) -> dict:
        return self._neighbours("related", node, session)

    def file(self, path: str, start: int | None = None, end: int | None = None, session: str | None = None) -> dict:
        s = self.sessions.get(session)
        out = retrieval.read_text(self.index.root, path, start, end)
        if s is not None and out["total_lines"]:
            s.log("file", None, {"file": out["path"], "start": out["start"], "end": out["end"]}, out["sha256"], True)
        return out

    def readiness(self, session: str, node: str) -> dict:
        if session is None:
            raise SessionError("'session' is required")
        return check_edit_readiness(self.index, self.sessions.get(session), node)

    def session_log(self, session: str) -> dict:
        s = self.sessions.get(session, create=False)
        if s is None:
            raise RetrievalError("not_found", f"no session: {session}")
        return s.to_json()

    # -- request dispatch (worker protocol and API)

    def handle(self, op: str, args: dict[str, Any]) -> tuple[int, dict]:
        """Run one operation; return (HTTP status, JSON body). Never raises for bad input."""
        fn = {
            "error": lambda a: self.map_error(text=a.get("text"), node=a.get("node")),
            "slice": lambda a: self.slice(session=a.get("session"), text=a.get("text"), node=a.get("node"),
                                          mapping=a.get("mapping"), depth=a.get("depth"),
                                          max_functions=a.get("max_functions"), max_lines=a.get("max_lines")),
            "function": lambda a: self.function(_req(a, "node"), a.get("session")),
            "callers": lambda a: self.callers(_req(a, "node"), a.get("session")),
            "callees": lambda a: self.callees(_req(a, "node"), a.get("session")),
            "related": lambda a: self.related(_req(a, "node"), a.get("session")),
            "file": lambda a: self.file(_req(a, "path"), _int(a, "start"), _int(a, "end"), a.get("session")),
            "readiness": lambda a: self.readiness(a.get("session"), _req(a, "node")),
            "session": lambda a: self.session_log(_req(a, "session")),
        }.get(op)
        if fn is None:
            return 404, _err("not_found", f"no such operation: {op}")
        if not isinstance(args, dict):
            return 400, _err("bad_request", "arguments must be a JSON object")
        try:
            return 200, fn(args)
        except RetrievalError as exc:
            return STATUS.get(exc.code, 400), _err(exc.code, str(exc))
        except (MappingError, SliceError, SessionError, TypeError, ValueError) as exc:
            return 400, _err("bad_request", str(exc))


def _err(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def _req(args: dict, key: str) -> str:
    v = args.get(key)
    if not isinstance(v, str) or not v:
        raise ValueError(f"'{key}' is required")
    return v


def _int(args: dict, key: str) -> int | None:
    v = args.get(key)
    if v is None:
        return None
    if isinstance(v, str) and v.isdigit():
        return int(v)
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    raise ValueError(f"'{key}' must be a non-negative integer")
