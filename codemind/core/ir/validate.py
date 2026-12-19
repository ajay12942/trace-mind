"""Validate a serialised graph: JSON Schema plus graph-level invariants.

JSON Schema cannot express referential rules, so ``validate_graph`` also checks:
  * node ids are unique;
  * every edge endpoint names an existing node (so every static edge does);
  * nodes and edges are in canonical sorted order (determinism).
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any

from jsonschema import Draft202012Validator


class GraphValidationError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors[:10]) + (" ..." if len(errors) > 10 else ""))
        self.errors = errors


@lru_cache(maxsize=1)
def load_schema() -> dict[str, Any]:
    text = resources.files("codemind.schemas").joinpath("graph.schema.json").read_text("utf-8")
    return json.loads(text)


def _edge_key(e: dict[str, Any]) -> tuple:
    site = (e["site"]["file"], e["site"]["line"]) if e.get("site") else ("", 0)
    return (e["from"], e["to"], e["kind"], site, e["provenance"])


def collect_errors(doc: Any) -> list[str]:
    validator = Draft202012Validator(load_schema())
    errors = [
        f"{'/'.join(map(str, err.absolute_path)) or '<root>'}: {err.message}"
        for err in sorted(validator.iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))
    ]
    if errors:
        return errors  # structural problems make the semantic checks meaningless

    ids = [n["id"] for n in doc["nodes"]]
    id_set = set(ids)
    if len(id_set) != len(ids):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        errors.append(f"duplicate node ids: {dupes}")
    if ids != sorted(ids):
        errors.append("nodes are not sorted by id")

    for i, e in enumerate(doc["edges"]):
        for end in ("from", "to"):
            if e[end] not in id_set:
                errors.append(f"edges/{i}: {end} '{e[end]}' is not a node ({e['provenance']} {e['kind']})")
    keys = [_edge_key(e) for e in doc["edges"]]
    if keys != sorted(keys):
        errors.append("edges are not in canonical order")
    return errors


def validate_graph(doc: Any) -> None:
    """Raise GraphValidationError if ``doc`` is not a valid CodeMind graph."""
    errors = collect_errors(doc)
    if errors:
        raise GraphValidationError(errors)
