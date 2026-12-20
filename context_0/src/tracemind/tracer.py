"""Step 3 (TODO): run the target, capture the crash, slice the lineage.

Planned:
  - subprocess.run(["python", "main.py"], cwd=repo) and capture stderr.
  - Parse the traceback's (file, line) frames.
  - Match frames to graph nodes and walk back 2-3 hops for the lineage.
"""
