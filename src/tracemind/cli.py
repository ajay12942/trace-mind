"""trace-mind command line entry point.

Context 0 only wires up Step 2 (the static graph). Steps 3 and 4 (trace +
visualize, then the LLM agent) get added as those files come online.
"""

from pathlib import Path

import typer

from tracemind import parser, tracer, visualizer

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


@app.command()
def trace(
    repo: Path = typer.Argument(_DEFAULT_REPO, help="Path to the target repo."),
    entry: str = typer.Option("main.py", help="Entry-point script to run."),
    out: Path = typer.Option(Path("mindmap.md"), help="Where to write the Mermaid mind map."),
    html: Path = typer.Option(Path("wireframe.html"), help="Where to write the interactive wireframe."),
    max_hops: int = typer.Option(3, help="Callers to keep above the crash node."),
):
    """Run REPO, slice the crash lineage, and write a Mermaid mind map."""
    typer.echo(f"Building call graph for: {repo}")
    g = parser.build_graph(repo)

    typer.echo(f"Running {entry} ...")
    result = tracer.trace(repo, g, entry=entry, max_hops=max_hops)

    if not result.ran:
        typer.echo("Target exited without a traceback — nothing to trace.")
        raise typer.Exit(code=0)

    typer.echo(f"\nError: {result.error}")
    typer.echo(f"Crash node: {result.crash_node}")
    typer.echo("Lineage (caller -> ... -> crash):")
    for i, hop in enumerate(result.lineage):
        # Only hops that have a caller in-slice can be confirmed/unconfirmed.
        mark = "" if (i == 0 or hop.confirmed_by_graph) else "  [edge not in static graph]"
        typer.echo(f"  {hop.frame.node_id}  (line {hop.frame.line}){mark}")

    md_path = visualizer.write_mindmap(result, out)
    html_path = visualizer.write_wireframe_html(result, g, html)
    typer.echo(f"\nMermaid mind map : {md_path.resolve()}")
    typer.echo(f"Wireframe (open in browser): {html_path.resolve()}")


if __name__ == "__main__":
    app()
