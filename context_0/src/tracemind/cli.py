"""trace-mind command line entry point.

Context 0 only wires up Step 2 (the static graph). Steps 3 and 4 (trace +
visualize, then the LLM agent) get added as those files come online.
"""

from pathlib import Path

import typer

from tracemind import parser

app = typer.Typer(help="trace-mind: prune error lineage into a mind map.")

# Default to the bundled sample repo so `python -m tracemind.cli graph` just works.
_DEFAULT_REPO = Path(__file__).resolve().parents[2] / "sample_buggy_repo"


@app.callback()
def _main():
    """Force subcommand-style invocation (keeps `graph` a named command)."""


@app.command()
def graph(repo: Path = typer.Argument(_DEFAULT_REPO, help="Path to the target repo.")):
    """Build and print the static call graph for REPO."""
    typer.echo(f"Scanning: {repo}\n")
    g = parser.build_graph(repo)
    parser.print_graph(g)


if __name__ == "__main__":
    app()
