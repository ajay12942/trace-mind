"""Import an agent's own token-usage report (figure 3: actual agent consumption).

CodeMind cannot see what the agent sends to its model. The developer can import
what the agent or provider reported. Values are taken as reported, never adjusted
or estimated. Accepted formats:

  claude_code_result      ``claude -p --output-format json`` (one object, ``type: result``)
                          or ``--output-format stream-json`` (JSON lines; the ``result``
                          line's usage is used, the ``system``/``init`` line gives model/version)
  claude_code_transcript  a Claude Code session transcript (JSON lines); assistant
                          ``message.usage`` summed, one entry per ``message.id`` (last wins)
  generic                 {"input_tokens", "output_tokens", "cache_read_tokens",
                           "cache_write_tokens", "source"?, "agent"?, "model"?}
"""

from __future__ import annotations

import json
from typing import Any

FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
MAX_BYTES = 64 * 1024 * 1024


class UsageImportError(ValueError):
    pass


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _from_usage(u: dict) -> dict:
    return {"input_tokens": _int(u.get("input_tokens")), "output_tokens": _int(u.get("output_tokens")),
            "cache_read_tokens": _int(u.get("cache_read_input_tokens")),
            "cache_write_tokens": _int(u.get("cache_creation_input_tokens"))}


def _lines(text: str) -> list[dict]:
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            v = json.loads(line)
        except json.JSONDecodeError:
            raise UsageImportError(f"line {i} is not JSON") from None
        if isinstance(v, dict):
            out.append(v)
    return out


def parse_usage(text: str, source_name: str = "") -> dict:
    """Return {format, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
    agent, agent_version, model, messages, source_name}. Raises UsageImportError."""
    if len(text.encode("utf-8", errors="replace")) > MAX_BYTES:
        raise UsageImportError("usage file is larger than 64 MiB")
    text = text.lstrip("\ufeff")
    try:
        whole = json.loads(text)
    except json.JSONDecodeError:
        whole = None
    if isinstance(whole, dict):
        if whole.get("type") == "result" and isinstance(whole.get("usage"), dict):
            out = _from_usage(whole["usage"])
            models = sorted((whole.get("modelUsage") or {}).keys()) if isinstance(whole.get("modelUsage"), dict) else []
            return _finish(out, "claude_code_result", "Claude Code", None, ", ".join(models) or None, None, source_name)
        if any(k in whole for k in FIELDS):
            out = {k: _int(whole.get(k)) for k in FIELDS}
            return _finish(out, "generic", whole.get("agent"), whole.get("agent_version"), whole.get("model"), None,
                           source_name, whole.get("source"))
        raise UsageImportError("JSON object is neither a Claude Code result nor a generic usage object")
    records = _lines(text)
    if not records:
        raise UsageImportError("no JSON records found")
    results = [r for r in records if r.get("type") == "result" and isinstance(r.get("usage"), dict)]
    if results:
        init = next((r for r in records if r.get("type") == "system" and r.get("subtype") == "init"), {})
        out = _from_usage(results[-1]["usage"])
        return _finish(out, "claude_code_result", "Claude Code", init.get("claude_code_version"), init.get("model"),
                       None, source_name)
    by_id: dict[str, dict] = {}
    version = None
    models: set[str] = set()
    for r in records:
        m = r.get("message")
        if r.get("type") == "assistant" and isinstance(m, dict) and isinstance(m.get("usage"), dict) and m.get("id"):
            by_id[m["id"]] = m["usage"]
            if m.get("model"):
                models.add(m["model"])
            version = r.get("version") or version
    if not by_id:
        raise UsageImportError("no assistant usage records found (expected a Claude Code transcript or result)")
    total = {k: 0 for k in FIELDS}
    for u in by_id.values():
        for k, v in _from_usage(u).items():
            total[k] += v or 0
    return _finish(total, "claude_code_transcript", "Claude Code", version, ", ".join(sorted(models)) or None,
                   len(by_id), source_name)


def _finish(vals: dict, fmt: str, agent, version, model, messages, source_name, source=None) -> dict:
    if all(vals.get(k) is None for k in FIELDS):
        raise UsageImportError("the report contains no token counts")
    return {"format": fmt, **{k: vals.get(k) for k in FIELDS}, "agent": agent, "agent_version": version,
            "model": model, "messages": messages, "source_name": source_name or None,
            "source": source or {"claude_code_result": "Claude Code usage report",
                                 "claude_code_transcript": "Claude Code session transcript",
                                 "generic": "imported usage file"}[fmt]}
