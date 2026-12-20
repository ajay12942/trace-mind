import json
import subprocess
import sys
from pathlib import Path

import pytest

from codemind.cli.main import main
from codemind.core.ir.validate import validate_graph
from codemind.tests.conftest import EXAMPLE

REPO = Path(__file__).resolve().parents[2]
FOSSOLOGY = REPO / "fossology_mcp"


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "codemind.cli", *args], cwd=REPO, capture_output=True, timeout=120
    )


def test_analyze_to_file_validates(tmp_path):
    out = tmp_path / "graph.json"
    assert main(["analyze", str(EXAMPLE), "--json", "-o", str(out)]) == 0
    validate_graph(json.loads(out.read_text("utf-8")))


def test_two_runs_are_byte_identical(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    assert main(["analyze", str(EXAMPLE), "-o", str(a)]) == 0
    assert main(["analyze", str(EXAMPLE), "-o", str(b)]) == 0
    assert a.read_bytes() == b.read_bytes()
    assert b"\r\n" not in a.read_bytes()


def test_stdout_output_and_stderr_summary():
    proc = run_cli("analyze", str(EXAMPLE), "--json")
    assert proc.returncode == 0, proc.stderr
    validate_graph(json.loads(proc.stdout))
    err = proc.stderr.decode()
    assert "languages: python" in err and "files indexed: 5" in err and "static" in err and "inferred" in err


def test_stdout_matches_file_output(tmp_path):
    out = tmp_path / "g.json"
    assert main(["analyze", str(EXAMPLE), "-o", str(out)]) == 0
    assert run_cli("analyze", str(EXAMPLE)).stdout == out.read_bytes()


def test_default_path_is_cwd(tmp_path):
    (tmp_path / "m.py").write_text("def f():\n    pass\n")
    proc = subprocess.run([sys.executable, "-m", "codemind.cli", "analyze"], cwd=tmp_path, capture_output=True,
                          env={**__import__("os").environ, "PYTHONPATH": str(REPO)}, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["project"]["root"] == tmp_path.resolve().as_posix()


@pytest.mark.parametrize(
    "args, code, message",
    [
        (["analyze", "does/not/exist"], 2, "path does not exist"),
        (["analyze", str(EXAMPLE / "app" / "main.py")], 2, "not a directory"),
        (["analyze", str(EXAMPLE), "-o", "no/such/dir/out.json"], 2, "output directory does not exist"),
    ],
)
def test_invalid_input(args, code, message, capsys):
    assert main(args) == code
    assert message in capsys.readouterr().err


def test_no_python_files(tmp_path, capsys):
    (tmp_path / "readme.txt").write_text("hi")
    assert main(["analyze", str(tmp_path)]) == 1
    assert "no supported source files" in capsys.readouterr().err


def test_bad_arguments_exit_nonzero():
    assert run_cli("frobnicate").returncode != 0


@pytest.mark.skipif(not FOSSOLOGY.is_dir(), reason="FOSSology MCP repository not in workspace")
def test_fossology_mcp(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    assert main(["analyze", str(FOSSOLOGY), "-o", str(a)]) == 0
    assert main(["analyze", str(FOSSOLOGY), "-o", str(b)]) == 0
    assert a.read_bytes() == b.read_bytes()
    doc = json.loads(a.read_text("utf-8"))
    validate_graph(doc)
    ids = {n["id"] for n in doc["nodes"]}
    assert all(e["to"] in ids for e in doc["edges"] if e["provenance"] == "static")
