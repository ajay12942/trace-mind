"""Python adapter: traceback parsing, external-frame classification, tokens."""

from __future__ import annotations

from pathlib import Path

import pytest

from codemind.adapters.base import PLACEHOLDER, SourceFile
from codemind.adapters.python import PythonAdapter

FIXTURES = Path(__file__).parent / "fixtures" / "traces"
A = PythonAdapter()


def test_parses_frames_in_printed_order_with_code_lines():
    t = A.parse_trace((FIXTURES / "sample_app_direct.txt").read_text())
    assert t is not None and t.language == "python"
    assert [f.function for f in t.frames] == [
        "_run_module_as_main", "_run_code", "<module>", "main", "build_report", "describe", "area", "square"]
    assert [f.index for f in t.frames] == list(range(8))
    f = t.frames[3]
    assert (f.file, f.line, f.code) == (r"C:\deploy\sample_app\app\main.py", 30, "print(json.dumps(build_report(radius)))")
    assert t.frames[0].code is None  # frozen frames print no source line
    assert [f.scope for f in t.frames[:3]] == ["function", "function", "module"]
    assert t.exception_type == "TypeError"
    assert t.exception_message == "can't multiply sequence by non-int of type 'str'"
    assert t.chained == ()


def test_chained_exceptions_number_final_chain_zero():
    text = """Traceback (most recent call last):
  File "a.py", line 2, in f
    x = d["k"]
KeyError: 'k'

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "a.py", line 5, in g
    f()
  File "a.py", line 4, in f
    raise RuntimeError("wrapped")
RuntimeError: wrapped
"""
    t = A.parse_trace(text)
    assert [(f.function, f.chain) for f in t.frames] == [("f", 1), ("g", 0), ("f", 0)]
    assert (t.exception_type, t.exception_message) == ("RuntimeError", "wrapped")
    assert t.chained == (("KeyError", "'k'"),)


def test_log_prefix_dotted_type_multiline_message_and_repeats():
    text = """2026-01-01 12:00:00 ERROR request failed
Traceback (most recent call last):
  File "/srv/x/app.py", line 9, in handler
    return fetch()
  File "/srv/x/app.py", line 3, in fetch
    return fetch()
  [Previous line repeated 2 more times]
requests.exceptions.HTTPError: 500 Server Error
  for url: http://example.invalid/
"""
    t = A.parse_trace(text)
    assert [f.function for f in t.frames] == ["handler", "fetch"]
    assert t.exception_type == "requests.exceptions.HTTPError"
    assert t.exception_message == "500 Server Error\nfor url: http://example.invalid/"


def test_anonymous_and_missing_function_names():
    text = """Traceback (most recent call last):
  File "a.py", line 3, in <lambda>
  File "a.py", line 4, in <listcomp>
  File "a.py", line 7
ZeroDivisionError: division by zero
"""
    t = A.parse_trace(text)
    assert [f.scope for f in t.frames] == ["anonymous", "anonymous", "unknown"]
    assert t.frames[2].function is None


def test_exception_group_frames_are_flattened():
    text = """  + Exception Group Traceback (most recent call last):
  |   File "a.py", line 10, in <module>
  |     main()
  | ExceptionGroup: two problems (2 sub-exceptions)
  +-+---------------- 1 ----------------
    | Traceback (most recent call last):
    |   File "a.py", line 3, in one
    |     raise ValueError("v")
    | ValueError: v
    +------------------------------------
"""
    t = A.parse_trace(text)
    assert [f.function for f in t.frames] == ["<module>", "one"]


def test_lone_exception_line_has_no_frames_and_plain_text_is_not_a_trace():
    t = A.parse_trace("ValueError: 'folder_id' must be a positive integer, got -1.")
    assert t is not None and t.frames == ()
    assert t.exception_type == "ValueError"
    assert A.parse_trace("'folder_id' must be a positive integer, got -1.") is None
    assert A.parse_trace("Note: this is just prose") is None
    assert A.parse_trace("") is None
    assert A.parse_trace("create_folder") is None


def test_malformed_input_never_raises():
    for text in ["Traceback (most recent call last):", 'File "x', "\x00\x01", "Traceback (most recent call last):\n  File"]:
        A.parse_trace(text)  # no exception


@pytest.mark.parametrize("path, expected", [
    ("<frozen runpy>", "frozen"),
    ("<string>", "generated"),
    ("/usr/lib/python3.12/json/__init__.py", "stdlib"),
    (r"C:\Users\me\AppData\Local\Programs\Python\Python312\Lib\asyncio\runners.py", "stdlib"),
    ("/opt/venv/lib/python3.12/site-packages/mcp/base.py", "site-packages"),
    ("/usr/lib/python3/dist-packages/yaml/__init__.py", "site-packages"),
    ("/home/me/proj/.venv/bin/tool.py", "virtualenv"),
    ("/srv/app/fossology_mcp/server.py", None),
    ("app/main.py", None),
])
def test_external_frame_classification(path, expected, tmp_path):
    assert A.external_frame(path, tmp_path) == expected


def test_virtualenv_inside_root_detected_by_pyvenv_cfg(tmp_path):
    (tmp_path / "myenv" / "lib").mkdir(parents=True)
    (tmp_path / "myenv" / "pyvenv.cfg").write_text("home = x\n")
    assert A.external_frame(str(tmp_path / "myenv" / "lib" / "x.py"), tmp_path) == "virtualenv"
    assert A.external_frame(str(tmp_path / "pkg" / "x.py"), tmp_path) is None


def test_tokens_identifiers_strings_and_fstring_placeholders(tmp_path):
    (tmp_path / "m.py").write_text(
        'def f(folder_id):\n'
        '    raise ValueError(f"\'folder_id\' must be positive, got {folder_id}.")\n'
        'X = "a" "b"\n', encoding="utf-8")
    toks = A.tokens(SourceFile(tmp_path, "m.py"))
    strings = [(t.line, t.text) for t in toks if t.kind == "string"]
    assert strings == [(2, f"'folder_id' must be positive, got {PLACEHOLDER}."), (3, "ab")]
    idents = {(t.line, t.text) for t in toks if t.kind == "identifier"}
    assert {(1, "f"), (1, "folder_id"), (2, "ValueError"), (2, "folder_id"), (3, "X")} <= idents
    assert toks == sorted(toks, key=lambda t: (t.line, t.kind, t.text))
