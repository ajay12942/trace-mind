"""docs/phase4-tools.md must match the live tool definitions."""

from codemind.tests.support.gen_tools_doc import DOC, render


def test_tools_doc_is_current():
    assert DOC.read_text("utf-8") == render(), \
        "phase4-tools.md is stale; run: python -m codemind.tests.support.gen_tools_doc"
