"""HIDDEN acceptance test for the Phase 4 evaluation task (FOSSology MCP).

Task: add ID validation to `list_uploads`, `list_jobs` and `get_job_status`, following
the existing validator conventions (validators.py raises ValueError with a message
naming the field, e.g. "'folder_id' must be a positive integer, got 0.").

Independent of CodeMind: it imports the project under test (set FOSSOLOGY_REPO) and
replaces the network client with a fake. It is never shown to the agent and never
copied into the agent's working directory. Note: this test EXECUTES project code; it is
run by the evaluation harness, never by CodeMind.
"""

from __future__ import annotations

import asyncio
import importlib
import os
import sys
from pathlib import Path

import pytest

REPO = Path(os.environ["FOSSOLOGY_REPO"]).resolve()


class FakeClient:
    def __init__(self):
        self.calls = []

    async def list_uploads(self, folder_id=None):
        self.calls.append(("list_uploads", folder_id))
        return [{"id": 1}]

    async def list_jobs(self, upload_id=None):
        self.calls.append(("list_jobs", upload_id))
        return [{"id": 2}]

    async def get_job(self, job_id):
        self.calls.append(("get_job", job_id))
        return {"id": job_id, "status": "Completed"}


@pytest.fixture
def server(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO))
    for m in ("server", "validators", "fossology_client"):
        sys.modules.pop(m, None)
    srv = importlib.import_module("server")
    fake = FakeClient()
    monkeypatch.setattr(srv, "_get_client", lambda: fake)
    srv._fake = fake
    return srv


def run(coro):
    return asyncio.run(coro)


def _tool(fn):
    # FastMCP's @mcp.tool() returns the original coroutine function in current versions.
    return getattr(fn, "fn", fn)


@pytest.mark.parametrize("bad", [0, -1, -100])
def test_list_uploads_rejects_bad_folder_id(server, bad):
    with pytest.raises(ValueError, match=r"'folder_id'.*positive integer"):
        run(_tool(server.list_uploads)(folder_id=bad))
    assert server._fake.calls == []


@pytest.mark.parametrize("bad", [0, -1])
def test_list_jobs_rejects_bad_upload_id(server, bad):
    with pytest.raises(ValueError, match=r"'upload_id'.*positive integer"):
        run(_tool(server.list_jobs)(upload_id=bad))
    assert server._fake.calls == []


@pytest.mark.parametrize("bad", [0, -7])
def test_get_job_status_rejects_bad_job_id(server, bad):
    with pytest.raises(ValueError, match=r"'job_id'.*positive integer"):
        run(_tool(server.get_job_status)(job_id=bad))
    assert server._fake.calls == []


def test_valid_and_optional_ids_still_work(server):
    run(_tool(server.list_uploads)())
    run(_tool(server.list_uploads)(folder_id=3))
    run(_tool(server.list_jobs)())
    run(_tool(server.list_jobs)(upload_id=7))
    run(_tool(server.get_job_status)(job_id=5))
    assert server._fake.calls == [("list_uploads", None), ("list_uploads", 3), ("list_jobs", None),
                                  ("list_jobs", 7), ("get_job", 5)]


def test_validation_follows_validators_module_convention(server):
    """The checks live in validators.py (the existing convention), not inline in server.py."""
    val = importlib.import_module("validators")
    src = (REPO / "server.py").read_text("utf-8")
    assert "< 1" not in src and "<= 0" not in src, "ID checks should be in validators.py"
    assert val._validate_folder_id is not None and val._validate_upload_id is not None


def test_existing_validation_unchanged(server):
    val = importlib.import_module("validators")
    with pytest.raises(ValueError, match=r"^'folder_id' must be a positive integer, got 0\.$"):
        val._validate_folder_id(0)
    with pytest.raises(ValueError, match=r"^'upload_id' must be a positive integer, got 0\.$"):
        val._validate_upload_id(0)
