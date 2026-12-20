"""Phase 4 evaluation harness (FOSSology MCP task). Not part of the CodeMind package.

    python eval/phase4/run_eval.py validate            # no AI: prove the hidden test fails on the
                                                       # original repo and passes on the reference
    python eval/phase4/run_eval.py prepare --runs 3    # no AI: write per-run copies + exact commands
    python eval/phase4/run_eval.py run --condition A|B --runs 3 --i-consent-to-send-source-to-provider

`run` starts a real agent (Claude Code headless), which sends repository source to an
external AI provider. It refuses to start without the consent flag. Condition A: the agent
with its native tools only. Condition B: the same agent plus CodeMind over MCP (its native
tools stay available). Each run works on a fresh temporary copy of fossology_mcp/; the
hidden acceptance test and the reference solution are never copied into it.

Every number in the results comes from a recorded artefact (agent result JSON, CodeMind
session log, pytest exit code). Nothing is estimated except where labelled (chars ÷ 4).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PROJECT = REPO / "fossology_mcp"
HIDDEN = HERE / "hidden" / "test_acceptance.py"
REFERENCE = HERE / "reference" / "apply_reference.py"
PROMPT = (HERE / "task_prompt.md").read_text("utf-8").split("---", 1)[1].strip()
PY = sys.executable
CONSENT_FLAG = "--i-consent-to-send-source-to-provider"


def copy_project(dst: Path) -> Path:
    shutil.copytree(PROJECT, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return dst


def repo_size(root: Path) -> dict:
    files = sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)
    chars = sum(len(p.read_text("utf-8")) for p in files)
    return {"python_files": len(files), "lines": sum(len(p.read_text("utf-8").splitlines()) for p in files),
            "chars": chars, "est_tokens": math.ceil(chars / 4), "estimator": "ceil(chars / 4), not a tokenizer count"}


def acceptance(copy: Path) -> dict:
    """Run the hidden test against a copy. Executes project code (harness only, never CodeMind)."""
    t0 = time.perf_counter()
    r = subprocess.run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(HIDDEN.parent),
                        str(HIDDEN)], capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "FOSSOLOGY_REPO": str(copy), "PYTHONDONTWRITEBYTECODE": "1"})
    last = (r.stdout.strip().splitlines() or [""])[-1]
    return {"passed": r.returncode == 0, "exit_code": r.returncode, "summary": last,
            "duration_s": round(time.perf_counter() - t0, 2)}


def cmd_validate(a) -> int:
    with tempfile.TemporaryDirectory() as t:
        orig = acceptance(copy_project(Path(t) / "original"))
        ref_copy = copy_project(Path(t) / "reference")
        subprocess.run([PY, str(REFERENCE), str(ref_copy)], check=True)
        ref = acceptance(ref_copy)
    out = {"repo_size": repo_size(PROJECT), "original": orig, "reference": ref,
           "valid": (not orig["passed"]) and ref["passed"]}
    print(json.dumps(out, indent=2))
    return 0 if out["valid"] else 1


def _mcp_config(path: Path, copy: Path) -> Path:
    cfg = {"mcpServers": {"codemind": {"command": PY, "args": ["-m", "codemind.cli.main", "serve-agent", "--root",
                                                                 str(copy)]}}}
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return path


def _agent_cmd(condition: str, mcp_cfg: Path | None, empty_cfg: Path) -> list[str]:
    cmd = ["claude", "-p", PROMPT, "--output-format", "json", "--permission-mode", "acceptEdits", "--strict-mcp-config",
           "--mcp-config", str(mcp_cfg if condition == "B" else empty_cfg)]
    return cmd


def cmd_prepare(a) -> int:
    out_dir = Path(a.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    empty = out_dir / "mcp-empty.json"
    empty.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    plan = []
    for cond in ("A", "B"):
        for i in range(1, a.runs + 1):
            run_dir = out_dir / f"{cond}{i}"
            if run_dir.exists():
                shutil.rmtree(run_dir)
            copy = copy_project(run_dir / "fossology_mcp")
            cfg = _mcp_config(run_dir / "mcp.json", copy) if cond == "B" else None
            plan.append({"run": f"{cond}{i}", "cwd": str(copy), "command": _agent_cmd(cond, cfg, empty),
                         "needs_workspace": cond == "B"})
    (out_dir / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    print(f"prepared {len(plan)} runs in {out_dir} (nothing was executed; see plan.json)")
    return 0


def _start_workspace(copy: Path, state: Path) -> subprocess.Popen:
    env = {**os.environ, "CODEMIND_STATE_DIR": str(state)}
    p = subprocess.Popen([PY, "-m", "codemind.cli", "start", str(copy), "--no-open"], env=env, cwd=REPO,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    for line in p.stdout:
        if line.startswith("Open http://"):
            return p
    raise RuntimeError(f"workspace did not start: {p.stderr.read()}")


def _codemind_figures(state: Path) -> dict | None:
    logs = sorted((state / "sessions").glob("ag-*.jsonl"))
    if not logs:
        return None
    recs = [json.loads(x) for x in logs[-1].read_text("utf-8").splitlines()]
    calls = [r for r in recs if r["type"] == "call"]
    chars = sum(c["sizes"]["chars"] for c in calls)
    return {"session_log": str(logs[-1]), "calls": len(calls), "by_tool": sorted({c["tool"] for c in calls}),
            "chars": chars, "est_tokens": math.ceil(chars / 4)}


def cmd_run(a) -> int:
    if not a.consent:
        print("refused: `run` starts a real AI agent that sends repository source to an external provider.\n"
              f"Re-run with {CONSENT_FLAG} only after the project owner has explicitly approved it.", file=sys.stderr)
        return 3
    from codemind.core.agent.usage_import import parse_usage

    out_dir = Path(a.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    empty = out_dir / "mcp-empty.json"
    empty.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    results = []
    for i in range(1, a.runs + 1):
        name = f"{a.condition}{i}"
        run_dir = out_dir / name
        if run_dir.exists():
            shutil.rmtree(run_dir)
        copy = copy_project(run_dir / "fossology_mcp")
        state = run_dir / "codemind-state"
        ws = _start_workspace(copy, state) if a.condition == "B" else None
        try:
            cfg = _mcp_config(run_dir / "mcp.json", copy) if a.condition == "B" else None
            t0 = time.perf_counter()
            r = subprocess.run(_agent_cmd(a.condition, cfg, empty), cwd=copy, capture_output=True, text=True,
                               encoding="utf-8", env={**os.environ, "CODEMIND_STATE_DIR": str(state)},
                               timeout=a.timeout)
            wall = round(time.perf_counter() - t0, 1)
        finally:
            if ws:
                ws.terminate()
        (run_dir / "agent_result.json").write_text(r.stdout, encoding="utf-8")
        (run_dir / "agent_stderr.txt").write_text(r.stderr, encoding="utf-8")
        try:
            usage = parse_usage(r.stdout, "agent_result.json")
        except Exception as exc:  # noqa: BLE001 - record, never invent
            usage = {"error": str(exc)}
        rec = {"run": name, "condition": a.condition, "exit_code": r.returncode, "wall_s": wall,
               "acceptance": acceptance(copy), "agent_reported_usage": usage,
               "codemind_retrieval": _codemind_figures(state) if a.condition == "B" else None,
               "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        (run_dir / "record.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
        results.append(rec)
        print(json.dumps(rec), flush=True)
    (out_dir / f"results-{a.condition}.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate")
    p = sub.add_parser("prepare")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--out", default=str(HERE / "runs"))
    r = sub.add_parser("run")
    r.add_argument("--condition", choices=["A", "B"], required=True)
    r.add_argument("--runs", type=int, default=3)
    r.add_argument("--out", default=str(HERE / "runs"))
    r.add_argument("--timeout", type=int, default=1800)
    r.add_argument(CONSENT_FLAG, dest="consent", action="store_true")
    a = ap.parse_args()
    return {"validate": cmd_validate, "prepare": cmd_prepare, "run": cmd_run}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
