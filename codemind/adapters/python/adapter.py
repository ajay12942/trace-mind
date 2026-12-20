"""PythonAdapter: the LanguageAdapter implementation for Python."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from codemind.adapters.base import LanguageAdapter, ParsedFile, ParsedTrace, Resolution, SourceFile, Token, walk_files
from codemind.adapters.python import tokens, trace
from codemind.adapters.python.extract import LANG, extract
from codemind.adapters.python.resolve import Resolver
from codemind.core.ir.model import Graph, make_id

PY_SKIP_DIRS = {"__pycache__", "site-packages", ".eggs"}
PROJECT_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile", "tox.ini")
CLI_DECORATORS = {"command", "group"}  # click / typer style: @app.command(), @cli.group()
MCP_DECORATORS = {"tool", "resource", "prompt"}  # MCP servers: @mcp.tool()


def _is_venv(path: Path) -> bool:
    return (path / "pyvenv.cfg").is_file()


def _is_test_file(rel: str) -> bool:
    parts = rel.split("/")
    name = parts[-1]
    return name.startswith("test_") or name.endswith("_test.py") or any(p in ("tests", "test") for p in parts[:-1])


def _decorator_kind(dec: str) -> str | None:
    head = re.sub(r"\(.*", "", dec, flags=re.S).strip()
    if "." not in head:
        return None
    last = head.rsplit(".", 1)[-1]
    if last in CLI_DECORATORS:
        return "cli_command"
    if last in MCP_DECORATORS:
        return "mcp_handler"
    return None


class PythonAdapter(LanguageAdapter):
    language = LANG

    def is_project(self, root: Path) -> bool:
        """True if root looks like a Python project (markers or any .py file)."""
        return any((root / m).is_file() for m in PROJECT_MARKERS) or bool(self.detect(root))

    def detect(self, root: Path) -> list[SourceFile]:
        return list(walk_files(root, (".py",), PY_SKIP_DIRS, _is_venv))

    def parse(self, file: SourceFile) -> ParsedFile:
        return extract(file)

    def resolve(self, graph: Graph, parsed: list[ParsedFile]) -> Resolution:
        return Resolver(graph, parsed).run()

    # -- Phase 3 hooks
    def parse_trace(self, text: str) -> ParsedTrace | None:
        return trace.parse_trace(text)

    def external_frame(self, path: str, root: Path) -> str | None:
        return trace.external_frame(path, root)

    def tokens(self, file: SourceFile) -> list[Token]:
        return tokens.tokens(file)

    def entry_points(self, graph: Graph) -> dict[str, str]:
        out: dict[str, str] = {}
        for nid in sorted(graph.nodes):
            node = graph.nodes[nid]
            if node.language != LANG or node.kind == "external":
                continue
            if node.kind == "file" and "main_block_line" in node.metadata:
                out[nid] = "main_block"
                continue
            if node.kind != "function":
                continue
            for dec in node.metadata.get("decorators", []):
                kind = _decorator_kind(dec)
                if kind:
                    out[nid] = kind
                    break
            if nid in out or not _is_test_file(node.file or ""):
                continue
            qual = nid.split("::", 1)[1]
            if "." not in qual and node.name.startswith("test"):
                out[nid] = "test"
            elif qual.count(".") == 1 and node.name.startswith("test"):
                cls = graph.nodes.get(make_id(LANG, node.file, qual.split(".")[0]))
                if cls and (cls.name.startswith("Test") or any("TestCase" in b for b in cls.metadata.get("bases", []))):
                    out[nid] = "test"
        out.update(self._console_scripts(graph))
        return out

    def _console_scripts(self, graph: Graph) -> dict[str, str]:
        """[project.scripts] targets from pyproject.toml (read as data, never executed)."""
        path = Path(graph.root) / "pyproject.toml"
        try:
            data = tomllib.loads(path.read_text("utf-8"))
        except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
            return {}
        project = data.get("project", {})
        specs = list(project.get("scripts", {}).values()) + list(project.get("gui-scripts", {}).values())
        out: dict[str, str] = {}
        for spec in specs:
            if not isinstance(spec, str) or ":" not in spec:
                continue
            module, func = (s.strip() for s in spec.split(":", 1))
            func = func.split("[", 1)[0].strip()
            for root in ("", "src"):
                prefix = f"{root}/" if root else ""
                base = prefix + module.replace(".", "/")
                for rel in (f"{base}.py", f"{base}/__init__.py"):
                    nid = make_id(LANG, rel, func)
                    if nid in graph.nodes:
                        out[nid] = "console_script"
        return out
