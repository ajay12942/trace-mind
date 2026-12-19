# Trace fixtures

Every fixture here is **constructed**: written by hand from the project sources, not captured from a
run. CodeMind never executes analysed code, so it can't produce a real traceback by itself. A real
traceback pasted in from a developer's run would be added with a `REAL` label and its source.

| file | project | kind | real or constructed |
|---|---|---|---|
| `sample_app_direct.txt` | `codemind/examples/sample_app` | traceback: frozen frames, `<module>`, 6 project frames | constructed |
| `sample_app_external.txt` | `codemind/examples/sample_app` | traceback: stdlib, site-packages and non-project frames | constructed |
| `fossology_create_folder.txt` | `fossology_mcp` | traceback: the `folder_id = -1` case in `create_folder` | constructed (exact message from `validators.py:88`) |
| `fossology_message.txt` | `fossology_mcp` | plain error message, no frames | constructed (same message) |

The FOSSology traceback uses absolute paths from a different checkout (`/srv/trace-mind/fossology_mcp/…`),
like a trace copied from someone else's machine. With `--root fossology_mcp`, the project-relative paths are
bare file names (`server.py`), so the frames resolve by suffix on the file name alone. They still map as
`direct`, because each name is unique in the project, but they carry the warning `resolved_by_file_name_only`.
