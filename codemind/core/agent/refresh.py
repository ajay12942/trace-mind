"""Graph re-analysis (refresh_graph, the UI button, `codemind refresh`).

The existing Phase 1 builder has no incremental mode (resolution runs over all
parsed files at once), so a refresh is a full re-analysis with the unchanged
``build_graph``: parsing only, nothing imported or executed, nothing written in
the project. The new graph and manifest are written to CodeMind's own temp dir.
"""

from __future__ import annotations

import time
from pathlib import Path

from codemind.core.agent.freshness import build_with_manifest, write_manifest
from codemind.core.ir.validate import validate_graph

MAX_LISTED = 50
STATEMENT = "Re-analysis parsed project files only. No project file was written and no project code was executed."


def _edge_key(e: dict) -> tuple:
    site = e.get("site") or {}
    return (e["from"], e["to"], e["kind"], site.get("file"), site.get("line"), e["provenance"])


def _edge_out(e: dict) -> dict:
    out = {"from": e["from"], "to": e["to"], "kind": e["kind"], "provenance": e["provenance"], "site": e["site"]}
    reason = (e.get("metadata") or {}).get("reason")
    if reason:
        out["reason"] = reason
    return out


def _counts(edges: list[dict]) -> dict:
    out = {"total": len(edges), "static": 0, "inferred": 0, "by_kind": {}}
    for e in edges:
        out[e["provenance"]] = out.get(e["provenance"], 0) + 1
        out["by_kind"][e["kind"]] = out["by_kind"].get(e["kind"], 0) + 1
    out["by_kind"] = dict(sorted(out["by_kind"].items()))
    return out


def graph_change(old: dict, new: dict) -> dict:
    on = {n["id"]: n for n in old["nodes"]}
    nn = {n["id"]: n for n in new["nodes"]}
    added = sorted(set(nn) - set(on))
    removed = sorted(set(on) - set(nn))
    changed = sorted(i for i in set(on) & set(nn)
                     if (on[i].get("range"), on[i].get("signature")) != (nn[i].get("range"), nn[i].get("signature")))
    oe = {_edge_key(e): e for e in old["edges"]}
    ne = {_edge_key(e): e for e in new["edges"]}
    ea = [ne[k] for k in sorted(set(ne) - set(oe))]
    er = [oe[k] for k in sorted(set(oe) - set(ne))]
    return {"nodes": {"added": added, "removed": removed, "changed": changed},
            "edges": {"added": _counts(ea), "removed": _counts(er),
                      "added_list": [_edge_out(e) for e in ea[:MAX_LISTED]],
                      "removed_list": [_edge_out(e) for e in er[:MAX_LISTED]],
                      "truncated": len(ea) > MAX_LISTED or len(er) > MAX_LISTED}}


def reanalyse(root: Path, adapters: list, old_doc: dict, old_manifest: dict, out_dir: Path) -> tuple[dict, dict, Path, dict]:
    """Returns (new_doc, new_manifest, new_graph_path, report)."""
    t0 = time.perf_counter()
    graph, _report, manifest = build_with_manifest(root, adapters)
    doc = graph.to_json()
    validate_graph(doc)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"graph-{manifest['revision']}-{int(time.time() * 1000)}.json"
    path.write_bytes(graph.dumps().encode("utf-8"))
    write_manifest(path, manifest)
    of, nf = old_manifest["files"], manifest["files"]
    report = {
        "graph_revision_before": old_manifest["revision"], "graph_revision_after": manifest["revision"],
        "changed": old_manifest["revision"] != manifest["revision"],
        "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
        "files": {"analysed": len(nf), "added": sorted(set(nf) - set(of)), "removed": sorted(set(of) - set(nf)),
                  "modified": sorted(f for f in set(of) & set(nf) if of[f] != nf[f])},
        "graph_change": graph_change(old_doc, doc),
        "stale_files_after": [{"path": p, "reason": "modified_during_analysis"}
                              for p in manifest.get("modified_during_analysis", [])],
        "statement": STATEMENT,
    }
    return doc, manifest, path, report
