"""Reference solution, applied ONLY to a temporary copy to prove the hidden test can pass.

Never applied to the real fossology_mcp/ directory and never shown to an agent.
    python apply_reference.py <copy-of-fossology_mcp>
"""

import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
REAL = (Path(__file__).resolve().parents[3] / "fossology_mcp").resolve()
if root == REAL or not (root / "server.py").is_file():
    sys.exit(f"refusing: pass a temporary COPY of fossology_mcp, not {root}")

v = root / "validators.py"
v.write_text(v.read_text("utf-8") + '''

def _validate_job_id(job_id: int) -> None:
    if job_id < 1:
        raise ValueError(f"'job_id' must be a positive integer, got {job_id}.")


def validate_list_uploads(folder_id: int | None) -> None:
    if folder_id is not None:
        _validate_folder_id(folder_id)


def validate_list_jobs(upload_id: int | None) -> None:
    if upload_id is not None:
        _validate_upload_id(upload_id)


def validate_get_job_status(job_id: int) -> None:
    _validate_job_id(job_id)
''', encoding="utf-8")

s = root / "server.py"
src = s.read_text("utf-8")
src = src.replace("    validate_generate_report,\n", "    validate_generate_report,\n    validate_get_job_status,\n"
                  "    validate_list_jobs,\n    validate_list_uploads,\n", 1)
src = src.replace("    client = _get_client()\n    uploads = await client.list_uploads(",
                  "    validate_list_uploads(folder_id)\n    client = _get_client()\n    uploads = await client.list_uploads(", 1)
src = src.replace("    client = _get_client()\n    jobs = await client.list_jobs(",
                  "    validate_list_jobs(upload_id)\n    client = _get_client()\n    jobs = await client.list_jobs(", 1)
src = src.replace("    client = _get_client()\n    job = await client.get_job(",
                  "    validate_get_job_status(job_id)\n    client = _get_client()\n    job = await client.get_job(", 1)
assert src.count("validate_list_uploads(folder_id)") == 1 and src.count("validate_get_job_status(job_id)") == 1
s.write_text(src, encoding="utf-8")
print("reference applied to", root)
