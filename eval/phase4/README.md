# Phase 4 evaluation: FOSSology MCP ID-validation task

Status: **harness prepared and validated; no real-agent run has been performed.** Real-agent runs send
repository source to an external AI provider and need the project owner's explicit approval
(`run` refuses without `--i-consent-to-send-source-to-provider`).

## Task

The agent receives [task_prompt.md](task_prompt.md) verbatim: add ID validation to `list_uploads`, `list_jobs`
and `get_job_status` in `fossology_mcp/`, following the existing validator conventions. The prompt does not
mention CodeMind, the test, or which tools to use.

## Conditions

| | agent | tools |
|---|---|---|
| **A** | Claude Code, headless (`claude -p … --output-format json`) | native tools only (empty MCP config, `--strict-mcp-config`) |
| **B** | same agent, same prompt | native tools **plus** CodeMind via `codemind serve-agent` (a workspace is started on the run's copy) |

Each run works on a fresh temporary copy of `fossology_mcp/`. The hidden test and the reference solution are
never copied there. Default: 3 runs per condition.

## Acceptance (independent of CodeMind)

[hidden/test_acceptance.py](hidden/test_acceptance.py), run by the harness after the agent finishes. It
imports the edited project with a fake network client and checks:

- `list_uploads(folder_id=0|-1|-100)`, `list_jobs(upload_id=0|-1)`, `get_job_status(job_id=0|-7)` raise
  `ValueError` whose message names the field and says "positive integer" (the existing convention), **before**
  any client call;
- omitted optional IDs and valid IDs still reach the client unchanged;
- the checks live in `validators.py` (no inline `< 1` / `<= 0` in `server.py`);
- the existing `_validate_folder_id` / `_validate_upload_id` messages are unchanged.

The test executes project code; that is the harness, never CodeMind.

### Validation of the acceptance test (recorded, no AI involved)

`python eval/phase4/run_eval.py validate`, 2026-12-20:

| subject | result |
|---|---|
| original repository | **fails**: 7 failed, 3 passed |
| [reference solution](reference/apply_reference.py) on a temporary copy | **passes**: 10 passed |

## What is recorded per run

From artefacts only, never estimated or invented:

- `acceptance`: hidden test pass/fail, pytest summary line;
- `agent_reported_usage`: input, output, cache-read and cache-write tokens parsed from the agent's own result JSON
  (`codemind.core.agent.usage_import`); an error is recorded if the JSON can't be parsed;
- `codemind_retrieval` (B only): calls, tools used, characters and ≈ tokens (chars ÷ 4) from the CodeMind session
  log;
- wall time, agent exit code. Raw files: `agent_result.json`, `agent_stderr.txt`, `record.json`, the session
  log; all under `eval/phase4/runs/` (git-ignored).

Comparisons between A and B use only `agent_reported_usage` (the same tokenizer, reported by the agent) and
acceptance results. CodeMind's own figures describe what it returned, not what it saved.

## Repository size, and what that means

`fossology_mcp/`: **4 Python files, 1,040 lines, 36,585 characters, ≈ 9,147 estimated tokens** (chars ÷ 4).
The whole repository fits comfortably in an agent's context, and a capable agent can read all of it in a few
tool calls. Any difference in token use between A and B is therefore expected to be **small, possibly
negligible or negative** (CodeMind's responses add metadata). With 3 runs per condition, run-to-run variance
of the agent may exceed the difference. A repository of this size cannot show whether CodeMind helps on large
codebases; that would need a larger repository and more runs.

## Commands

```bash
python eval/phase4/run_eval.py validate                 # no AI
python eval/phase4/run_eval.py prepare --runs 3         # no AI: per-run copies + exact commands in runs/plan.json
# only after explicit approval:
python eval/phase4/run_eval.py run --condition A --runs 3 --i-consent-to-send-source-to-provider
python eval/phase4/run_eval.py run --condition B --runs 3 --i-consent-to-send-source-to-provider
```

The `run` path has not been exercised end to end (that would require a real agent run); only `validate`,
`prepare` and the consent refusal have been run.
