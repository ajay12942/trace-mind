"""Step 3: render the sliced crash lineage as a Mermaid mind map.

Emits a Markdown file containing a Mermaid ``flowchart`` where the lineage is a
top-down chain and the crash node is highlighted in red.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import networkx as nx

from tracemind.tracer import TraceResult


def _safe_id(node_id: str) -> str:
    """Turn 'db.py:fetch_profile' into a Mermaid-safe id like 'n_db_py_fetch_profile'."""
    return "n_" + re.sub(r"[^0-9a-zA-Z]+", "_", node_id).strip("_")


def to_mermaid(result: TraceResult) -> str:
    """Build the Mermaid flowchart source for the lineage."""
    lines = ["flowchart TD"]
    hops = result.lineage

    # Node declarations.
    for hop in hops:
        f = hop.frame
        lines.append(f'    {_safe_id(f.node_id)}["{f.node_id}<br/>line {f.line}"]')

    # Edges between consecutive hops; mark whether the static graph confirms it.
    for prev, cur in zip(hops, hops[1:]):
        label = "" if cur.confirmed_by_graph else "|?|"
        arrow = f"-->{label}" if label else "-->"
        lines.append(f"    {_safe_id(prev.frame.node_id)} {arrow} {_safe_id(cur.frame.node_id)}")

    # Highlight the crash node in red.
    if result.crash_node:
        crash = _safe_id(result.crash_node)
        lines.append("    classDef crash fill:#ffd6d6,stroke:#e01e37,stroke-width:2px,color:#5c0011;")
        lines.append(f"    class {crash} crash;")

    return "\n".join(lines)


def write_mindmap(result: TraceResult, out_path: str | Path) -> Path:
    """Write a Markdown file with the error summary + Mermaid diagram."""
    out = Path(out_path)
    mermaid = to_mermaid(result)
    crash = result.crash_node or "unknown"
    path_str = " → ".join(h.frame.node_id for h in result.lineage) or "(no lineage)"

    md = f"""# Crash mind map

**Error:** `{result.error}`

**Crash node:** `{crash}`

**Lineage:** {path_str}

```mermaid
{mermaid}
```
"""
    out.write_text(md, encoding="utf-8")
    return out


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>trace-mind · crash wireframe</title>
<style>
  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; overflow: hidden;
    font-family: -apple-system, "Segoe UI", Roboto, sans-serif; }
  #canvas { position: absolute; inset: 0; background:
    radial-gradient(circle, #d7dbe2 1px, transparent 1px) 0 0 / 22px 22px, #eef0f3;
    cursor: grab; }
  #canvas.panning { cursor: grabbing; }
  #world { position: absolute; top: 0; left: 0; transform-origin: 0 0; }
  svg.wires { position: absolute; top: 0; left: 0; overflow: visible; pointer-events: none; }
  .card { position: absolute; width: 460px; background: #fff; border: 1px solid #d0d4da;
    border-radius: 12px; box-shadow: 0 6px 20px rgba(20,28,45,.12); overflow: hidden; }
  .card .hd { display: flex; justify-content: space-between; align-items: center;
    padding: 9px 13px; font-weight: 600; font-size: 13px; color: #fff;
    background: #4b5bdc; cursor: grab; user-select: none; }
  .card.crash .hd { background: #e01e37; }
  .card .hd .ln { font-weight: 500; font-size: 11px; opacity: .85; }
  .card pre { margin: 0; padding: 12px 14px; font-size: 12.5px; line-height: 1.5;
    font-family: "Cascadia Code", "Consolas", ui-monospace, monospace;
    color: #1c2333; white-space: pre; overflow-x: auto; background: #fbfcfe; }
  #bar { position: absolute; top: 0; left: 0; right: 0; z-index: 5;
    display: flex; gap: 16px; align-items: center; padding: 10px 16px;
    background: rgba(255,255,255,.92); border-bottom: 1px solid #dde1e7;
    backdrop-filter: blur(4px); }
  #bar b { font-size: 14px; color: #1c2333; }
  #bar .err { font-family: ui-monospace, monospace; font-size: 12.5px; color: #e01e37;
    background: #ffe9ec; padding: 3px 9px; border-radius: 6px; }
  #bar .hint { margin-left: auto; font-size: 12px; color: #6a7383; }
  #bar button { font-size: 12px; padding: 5px 11px; border: 1px solid #c7ccd6;
    background: #fff; border-radius: 7px; cursor: pointer; }
</style>
</head>
<body>
<div id="bar">
  <b>trace-mind · crash path</b>
  <span class="err" id="err"></span>
  <span class="hint">drag cards · scroll to zoom · drag canvas to pan</span>
  <button id="reset">Reset view</button>
</div>
<div id="canvas"><div id="world"><svg class="wires" id="wires"></svg></div></div>
<script>
const NODES = __NODES__;
const EDGES = __EDGES__;
const ERROR = __ERROR__;
document.getElementById('err').textContent = ERROR;

const world = document.getElementById('world');
const svg = document.getElementById('wires');
const canvas = document.getElementById('canvas');
const SVGNS = 'http://www.w3.org/2000/svg';

// Arrowhead marker.
svg.innerHTML = '<defs><marker id="ah" markerWidth="12" markerHeight="12" refX="9" refY="5" '
  + 'orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#7a86b8"/></marker></defs>';

// Build cards.
NODES.forEach((n, i) => {
  const card = document.createElement('div');
  card.className = 'card' + (n.crash ? ' crash' : '');
  card.innerHTML = '<div class="hd"><span>' + n.label + '</span><span class="ln">'
    + n.lines + '</span></div><pre></pre>';
  card.querySelector('pre').textContent = n.code;
  world.appendChild(card);
  n.el = card;
});

// Initial vertical layout, measured after render.
let y = 70;
NODES.forEach(n => {
  const h = n.el.offsetHeight;
  n.x = 80; n.y = y; n.w = n.el.offsetWidth; n.h = h;
  n.el.style.left = n.x + 'px';
  n.el.style.top = n.y + 'px';
  y += h + 80;
});

function drawWires() {
  [...svg.querySelectorAll('path.wire')].forEach(p => p.remove());
  EDGES.forEach(e => {
    const a = NODES[e.from], b = NODES[e.to];
    const x1 = a.x + a.w / 2, y1 = a.y + a.h;
    const x2 = b.x + b.w / 2, y2 = b.y;
    const my = (y1 + y2) / 2;
    const path = document.createElementNS(SVGNS, 'path');
    path.setAttribute('class', 'wire');
    path.setAttribute('d', `M${x1},${y1} C${x1},${my} ${x2},${my} ${x2},${y2-6}`);
    path.setAttribute('fill', 'none');
    path.setAttribute('stroke', e.confirmed ? '#7a86b8' : '#d08a00');
    path.setAttribute('stroke-width', '2.5');
    if (!e.confirmed) path.setAttribute('stroke-dasharray', '6 5');
    path.setAttribute('marker-end', 'url(#ah)');
    svg.appendChild(path);
  });
}
drawWires();

// Pan + zoom on the world container.
let panX = 20, panY = 20, scale = 0.85;
function apply() { world.style.transform = `translate(${panX}px,${panY}px) scale(${scale})`; }
apply();

canvas.addEventListener('wheel', e => {
  e.preventDefault();
  const rect = canvas.getBoundingClientRect();
  const mx = e.clientX - rect.left, my = e.clientY - rect.top;
  const factor = e.deltaY < 0 ? 1.1 : 1 / 1.1;
  const ns = Math.min(2.5, Math.max(0.25, scale * factor));
  panX = mx - (mx - panX) * (ns / scale);
  panY = my - (my - panY) * (ns / scale);
  scale = ns; apply();
}, { passive: false });

// Drag: card (via header) or canvas (pan).
let drag = null;
canvas.addEventListener('mousedown', e => {
  const hd = e.target.closest('.hd');
  if (hd) {
    const n = NODES.find(n => n.el === hd.parentElement);
    drag = { type: 'card', n, sx: e.clientX, sy: e.clientY, ox: n.x, oy: n.y };
  } else {
    drag = { type: 'pan', sx: e.clientX, sy: e.clientY, ox: panX, oy: panY };
    canvas.classList.add('panning');
  }
});
window.addEventListener('mousemove', e => {
  if (!drag) return;
  const dx = (e.clientX - drag.sx) / (drag.type === 'card' ? scale : 1);
  const dy = (e.clientY - drag.sy) / (drag.type === 'card' ? scale : 1);
  if (drag.type === 'card') {
    drag.n.x = drag.ox + dx; drag.n.y = drag.oy + dy;
    drag.n.el.style.left = drag.n.x + 'px';
    drag.n.el.style.top = drag.n.y + 'px';
    drawWires();
  } else {
    panX = drag.ox + (e.clientX - drag.sx);
    panY = drag.oy + (e.clientY - drag.sy);
    apply();
  }
});
window.addEventListener('mouseup', () => { drag = null; canvas.classList.remove('panning'); });

document.getElementById('reset').onclick = () => { panX = 20; panY = 20; scale = 0.85; apply(); };
</script>
</body>
</html>
"""


def write_wireframe_html(result: TraceResult, graph: nx.DiGraph,
                         out_path: str | Path) -> Path:
    """Write a self-contained, interactive Figma-style wireframe of the crash path.

    Each lineage function becomes a draggable card showing its real source code;
    the crash node is red. Pan/zoom/drag are all client-side, no CDN needed.
    """
    out = Path(out_path)
    crash = result.crash_node

    nodes = []
    for hop in result.lineage:
        nid = hop.frame.node_id
        data = graph.nodes.get(nid, {})
        code = data.get("code", "# source unavailable")
        start, end = data.get("line", hop.frame.line), data.get("end_line")
        lines = f"lines {start}–{end}" if end else f"line {start}"
        nodes.append({"label": nid, "lines": lines, "code": code,
                      "crash": nid == crash})

    edges = [{"from": i, "to": i + 1,
              "confirmed": result.lineage[i + 1].confirmed_by_graph}
             for i in range(len(result.lineage) - 1)]

    html = (_HTML_TEMPLATE
            .replace("__NODES__", json.dumps(nodes))
            .replace("__EDGES__", json.dumps(edges))
            .replace("__ERROR__", json.dumps(result.error)))
    out.write_text(html, encoding="utf-8")
    return out
