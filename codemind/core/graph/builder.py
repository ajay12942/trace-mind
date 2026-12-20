"""Drive language adapters to build one graph. Language-neutral."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from codemind.adapters.base import LanguageAdapter
from codemind.core.ir.model import Graph


@dataclass
class BuildReport:
    files_by_language: dict[str, int] = field(default_factory=dict)
    file_errors: dict[str, str] = field(default_factory=dict)  # rel_path -> message


def build_graph(root: Path, adapters: Iterable[LanguageAdapter]) -> tuple[Graph, BuildReport]:
    root = root.resolve()
    graph = Graph(root=root.as_posix())
    report = BuildReport()
    for adapter in adapters:
        files = adapter.detect(root)
        if not files:
            continue
        graph.languages.add(adapter.language)
        report.files_by_language[adapter.language] = len(files)
        parsed = [adapter.parse(f) for f in files]
        for p in parsed:
            for n in p.nodes:
                graph.add_node(n)
            for e in p.edges:
                graph.add_edge(e)
            if p.error:
                report.file_errors[p.file.rel_path] = p.error
        resolution = adapter.resolve(graph, parsed)
        for n in resolution.nodes:
            graph.add_node(n)
        for e in resolution.edges:
            graph.add_edge(e)
        for nid, reason in sorted(adapter.entry_points(graph).items()):
            node = graph.nodes.get(nid)
            if node is not None:
                node.entry_point = True
                node.metadata["entry_reason"] = reason
    return graph, report
