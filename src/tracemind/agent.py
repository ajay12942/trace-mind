"""Step 4 (TODO): hand the sliced functions + stderr to an LLM.

Planned:
  - Send only the sliced functions and the traceback to the model.
  - Expose one tool: expand_node(node_id) to fetch one more hop up/down.
  - Print the root-cause explanation + tokens saved vs. the whole repo.

Target model: claude-opus-4-8 (or another current Claude model) via the
anthropic SDK. Confirm model id / params against the claude-api skill before
wiring this up.
"""
