"""codemind map-error / codemind slice."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

from codemind.cli.main import main
from codemind.tests.conftest import EXAMPLE

FIXTURES = Path(__file__).parent / "fixtures" / "traces"
DIRECT = FIXTURES / "sample_app_direct.txt"


def run(capsysbinary, *argv, stdin: str | None = None):
    if stdin is not None:
        sys.stdin = io.TextIOWrapper(io.BytesIO(stdin.encode("utf-8")), encoding="utf-8")
    try:
        code = main(list(argv))
    finally:
        sys.stdin = sys.__stdin__
    out, err = capsysbinary.readouterr()
    return code, out.decode("utf-8"), err.decode("utf-8")


def test_map_error_json(capsysbinary):
    code, out, _ = run(capsysbinary, "map-error", str(DIRECT), "--root", str(EXAMPLE), "--json")
    assert code == 0
    r = json.loads(out)
    assert [m["certainty"] for m in r["matches"]] == ["direct"] * 6


def test_map_error_stdin_and_summary(capsysbinary):
    code, out, _ = run(capsysbinary, "map-error", "-", "--root", str(EXAMPLE), stdin="slugify\n")
    assert code == 0
    assert "symbol" in out and "app/utils.py::slugify" in out


def test_map_error_nothing_mapped_exit_4(capsysbinary):
    code, out, _ = run(capsysbinary, "map-error", "-", "--root", str(EXAMPLE), "--json", stdin="does_not_exist")
    assert code == 4
    assert json.loads(out)["unmatched"][0]["reason"] == "no_function_named"


def test_map_error_bad_input(capsysbinary, tmp_path):
    code, _, err = run(capsysbinary, "map-error", str(tmp_path / "missing.txt"), "--root", str(EXAMPLE))
    assert code == 2 and "cannot read" in err
    code, _, _ = run(capsysbinary, "map-error", "-", "--root", str(EXAMPLE), stdin="   ")
    assert code == 2
    code, _, _ = run(capsysbinary, "map-error", "-", "--root", str(tmp_path / "nope"), stdin="x")
    assert code == 2


def test_slice_node_and_error_file(capsysbinary):
    code, out, _ = run(capsysbinary, "slice", "python:app/main.py::dispatch", "--root", str(EXAMPLE), "--json")
    assert code == 0
    s = json.loads(out)
    assert s["focus"] == ["python:app/main.py::dispatch"]
    code, out, _ = run(capsysbinary, "slice", str(DIRECT), "--root", str(EXAMPLE), "--json", "--max-functions", "3")
    s = json.loads(out)
    assert code == 0 and s["totals"]["functions"] <= 3 and s["cut"]
    code, out2, _ = run(capsysbinary, "slice", str(DIRECT), "--root", str(EXAMPLE), "--json", "--max-functions", "3")
    assert out == out2  # deterministic, byte for byte


def test_slice_summary_and_bad_budget(capsysbinary):
    code, out, _ = run(capsysbinary, "slice", str(DIRECT), "--root", str(EXAMPLE))
    assert code == 0 and out.startswith("slice: ") and "error_location" in out
    code, _, err = run(capsysbinary, "slice", str(DIRECT), "--root", str(EXAMPLE), "--depth", "9")
    assert code == 2 and "depth" in err
