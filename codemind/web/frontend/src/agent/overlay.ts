// Agent session -> map overlay and display helpers. Pure functions, unit tested.
//
// The agent overlay is its own layer, separate from the Phase 3 error mapping and slice:
//   full     : the agent received this function's source (amber fill + "full" badge)
//   relevant : returned as related (caller, callee, candidate) without full source (cyan dotted halo)
//   contains : a collapsed container standing in for either

import type { CallEntry, SessionDetail } from '../api';
import type { GraphIndex } from '../graph/model';

export type AgentMark = 'full' | 'relevant' | 'contains';

/** Which calls count: all of them, or only those up to and including `uptoSeq`. */
function within(seq: number, uptoSeq: number | null): boolean {
  return uptoSeq === null || seq <= uptoSeq;
}

export function agentNodes(d: SessionDetail | null, uptoSeq: number | null = null): { full: Set<string>; relevant: Set<string> } {
  const full = new Set<string>();
  const relevant = new Set<string>();
  for (const x of d?.inspected ?? []) if (within(x.seq, uptoSeq)) full.add(x.node);
  for (const x of d?.relevant ?? []) if (within(x.seq, uptoSeq) && !full.has(x.node)) relevant.add(x.node);
  return { full, relevant };
}

/** Nodes returned by one call (for highlighting a single history entry). */
export function callNodes(c: CallEntry | null): { full: Set<string>; relevant: Set<string> } {
  const full = new Set(c?.returned.full ?? []);
  const relevant = new Set((c?.returned.relevant ?? []).filter((n) => !full.has(n)));
  return { full, relevant };
}

/** Marks for map nodes; `visibleFor` maps any node to the map node that stands for it. */
export function agentMarks(
  nodes: { full: Set<string>; relevant: Set<string> },
  visibleFor: (id: string) => string | null,
): Map<string, AgentMark> {
  const out = new Map<string, AgentMark>();
  const rank: Record<AgentMark, number> = { full: 0, relevant: 1, contains: 2 };
  const put = (id: string, m: AgentMark) => {
    const prev = out.get(id);
    if (!prev || rank[m] < rank[prev]) out.set(id, m);
  };
  for (const [set, mark] of [[nodes.full, 'full'], [nodes.relevant, 'relevant']] as const) {
    for (const id of set) {
      const v = visibleFor(id);
      if (!v) continue;
      put(v, v === id ? mark : 'contains');
    }
  }
  return out;
}

/** File ids to expand so the agent's functions are on the map. */
export function agentFilesToExpand(g: GraphIndex, nodes: { full: Set<string>; relevant: Set<string> }): string[] {
  const files = new Set<string>();
  for (const id of [...nodes.full, ...nodes.relevant]) {
    const n = g.node(id);
    if (!n || n.kind === 'file' || n.kind === 'external') continue;
    const f = g.fileOf(id);
    if (f) files.add(f);
  }
  return [...files].sort();
}

export function fmtInt(n: number | null | undefined): string {
  return n === null || n === undefined ? '—' : n.toLocaleString('en-US');
}

/** Short, single-line rendering of a tool call's input. */
export function inputSummary(input: Record<string, unknown>, max = 90): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(input)) {
    const s = typeof v === 'string' ? JSON.stringify(v) : JSON.stringify(v);
    parts.push(`${k}=${s}`);
  }
  const out = parts.join(' ');
  return out.length > max ? out.slice(0, max - 1) + '…' : out;
}

export function shortNode(id: string): string {
  const i = id.indexOf(':');
  return i >= 0 ? id.slice(i + 1) : id;
}
