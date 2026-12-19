"""Step 4: hand the sliced functions + stderr to an LLM for root-cause diagnosis.

Gives the model exactly one tool, ``expand_node(node_id)``, so it can pull in
one more hop of the call graph (a caller or callee) if the initial slice isn't
enough to explain the crash. Every API call's token usage is recorded so the
caller can compare "slice only" vs. "slice + tool" token spend.

Model: gemini-2.5-flash (via GOOGLE_API_KEY). Swap MODEL to try others.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx
from google import genai
from google.genai import types

from tracemind.tracer import TraceResult

MODEL = "gemini-2.5-flash"

_EXPAND_NODE_DECL = types.FunctionDeclaration(
    name="expand_node",
    description=(
        "Fetch the full source code of one function in the static call graph, "
        "identified by its node id ('file.py:func_name'). Use this when the "
        "crash lineage you were given doesn't explain the bug and you need to "
        "see one more hop up (a caller) or down (a callee)."
    ),
    parameters_json_schema={
        "type": "object",
        "properties": {
            "node_id": {
                "type": "string",
                "description": "e.g. 'auth.py:resolve_user_id'",
            }
        },
        "required": ["node_id"],
    },
)
_TOOL = types.Tool(function_declarations=[_EXPAND_NODE_DECL])


@dataclass
class CallRecord:
    """Token usage for a single API round trip."""
    prompt_tokens: int
    output_tokens: int
    total_tokens: int
    tool_calls: list[str] = field(default_factory=list)  # node_ids requested this turn


@dataclass
class DiagnosisResult:
    final_text: str
    calls: list[CallRecord]

    @property
    def total_tokens(self) -> int:
        return sum(c.total_tokens for c in self.calls)

    @property
    def tool_call_count(self) -> int:
        return sum(len(c.tool_calls) for c in self.calls)


def _expand_node(graph: nx.DiGraph, node_id: str) -> str:
    """Local tool implementation: look up a node's source in the static graph."""
    data = graph.nodes.get(node_id)
    if data is None:
        return f"No such node '{node_id}' in the static call graph."
    code = data.get("code", "# source unavailable")
    return f"{node_id} (lines {data.get('line')}-{data.get('end_line')}):\n{code}"


def diagnose(
    prompt: str,
    graph: nx.DiGraph,
    client: genai.Client,
    *,
    enable_tool: bool,
    model: str = MODEL,
    max_rounds: int = 5,
) -> DiagnosisResult:
    """Run the diagnosis conversation and return the final answer + token usage.

    ``prompt`` is the user-visible task text (error + whatever slice of
    functions you chose to include). If ``enable_tool`` is True, the model may
    call ``expand_node`` to pull in more of the graph; otherwise it must answer
    from ``prompt`` alone.
    """
    config = types.GenerateContentConfig(tools=[_TOOL]) if enable_tool else None
    contents: list[types.Content] = [
        types.Content(role="user", parts=[types.Part(text=prompt)])
    ]
    calls: list[CallRecord] = []

    for _ in range(max_rounds):
        response = client.models.generate_content(
            model=model, contents=contents, config=config
        )
        usage = response.usage_metadata
        candidate = response.candidates[0]
        parts = candidate.content.parts or []
        fn_calls = [p for p in parts if p.function_call is not None]

        record = CallRecord(
            prompt_tokens=usage.prompt_token_count or 0,
            output_tokens=usage.candidates_token_count or 0,
            total_tokens=usage.total_token_count or 0,
            tool_calls=[fc.function_call.args.get("node_id", "?") for fc in fn_calls],
        )
        calls.append(record)

        if not fn_calls:
            text = "".join(p.text for p in parts if p.text)
            return DiagnosisResult(final_text=text, calls=calls)

        # Echo the model's turn (incl. function_call + thought_signature) back,
        # then answer each function_call with a function_response part.
        contents.append(candidate.content)
        response_parts = [
            types.Part(
                function_response=types.FunctionResponse(
                    id=fc.function_call.id,
                    name=fc.function_call.name,
                    response={
                        "result": _expand_node(
                            graph, fc.function_call.args.get("node_id", "")
                        )
                    },
                )
            )
            for fc in fn_calls
        ]
        contents.append(types.Content(role="user", parts=response_parts))

    return DiagnosisResult(
        final_text="(gave up after max_rounds without a final answer)", calls=calls
    )
