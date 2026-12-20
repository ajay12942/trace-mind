// Projection of the graph onto what the map shows.
//
// One rule (identical to codemind-server's aggregate()): every non-contains
// edge is moved to the nearest *visible* ancestor of each endpoint and grouped
// by (from, to, kind). Edges into externals, edges collapsing onto one visible
// node, and edges outside the current filters are dropped and counted.
// Nothing is ever added: each map edge lists the graph edges it stands for.

import type { GraphIndex } from './model';
import type { AggregatedEdge, EdgeStyle, GNode, Provenance } from './types';
import { PROVENANCES } from './types';

export interface Filters {
  /** Languages to show; null shows all. */
  languages: Set<string> | null;
  /** Path filter: "dir/" matches a directory prefix, anything else a substring. */
  path: string;
  /** Edge provenances to include. */
  provenance: Set<Provenance>;
}

export interface ViewState {
  expandedFiles: Set<string>;
  /** Functions/classes whose direct callers and callees are shown. */
  focused: Set<string>;
  filters: Filters;
}

export interface Dropped {
  contains: number;
  reads: number;
  external_target: number;
  same_node: number;
  hidden: number;
  filtered_provenance: number;
}

export interface Projection {
  visible: Set<string>;
  /** Nodes made visible only because they neighbour a focused node. */
  pinned: Set<string>;
  edges: AggregatedEdge[];
  underlyingTotal: number;
  dropped: Dropped;
}

export const ALL_PROVENANCE = (): Set<Provenance> => new Set<Provenance>(['static', 'inferred', 'observed']);

export function defaultFilters(): Filters {
  return { languages: null, path: '', provenance: ALL_PROVENANCE() };
}

export function emptyView(): ViewState {
  return { expandedFiles: new Set(), focused: new Set(), filters: defaultFilters() };
}

export function fileMatches(file: GNode, f: Filters): boolean {
  if (f.languages && !f.languages.has(file.language)) return false;
  const q = f.path.trim().toLowerCase().replace(/\\/g, '/');
  if (!q) return true;
  const p = (file.file ?? '').toLowerCase();
  return q.endsWith('/') ? p.startsWith(q) : p.includes(q);
}

const SHOWN_IN_FILE = new Set(['class', 'function', 'variable']);

/** Children of a file shown when it is expanded: top-level symbols and class members. */
export function expandedContents(g: GraphIndex, fileId: string): string[] {
  const out: string[] = [];
  for (const c of g.childrenOf(fileId)) {
    if (!SHOWN_IN_FILE.has(c.kind)) continue;
    out.push(c.id);
    if (c.kind === 'class') {
      for (const m of g.childrenOf(c.id)) if (SHOWN_IN_FILE.has(m.kind)) out.push(m.id);
    }
  }
  return out;
}

export function visibleNodes(g: GraphIndex, view: ViewState): { visible: Set<string>; pinned: Set<string> } {
  const visible = new Set<string>();
  const pinned = new Set<string>();
  const shownFiles = new Set<string>();
  for (const f of g.files) {
    if (!fileMatches(f, view.filters)) continue;
    shownFiles.add(f.id);
    visible.add(f.id);
    if (view.expandedFiles.has(f.id)) for (const id of expandedContents(g, f.id)) visible.add(id);
  }
  const reveal = (id: string, isPin: boolean) => {
    const file = g.fileOf(id);
    if (!file || !shownFiles.has(file)) return;
    if (!visible.has(id) && isPin) pinned.add(id);
    visible.add(id);
    for (const a of g.ancestors(id)) {
      if (a === file) break;
      visible.add(a);
    }
  };
  for (const id of view.focused) {
    if (!g.node(id)) continue;
    reveal(id, false);
    for (const i of [...(g.outEdges.get(id) ?? []), ...(g.inEdges.get(id) ?? [])]) {
      const e = g.doc.edges[i];
      if (e.kind !== 'calls' || !view.filters.provenance.has(e.provenance)) continue;
      const other = e.from === id ? e.to : e.from;
      if (g.node(other)?.kind === 'external') continue;
      reveal(other, true);
    }
  }
  return { visible, pinned };
}

function nearestVisible(g: GraphIndex, id: string, visible: Set<string>): string | null {
  let cur: string | undefined = id;
  while (cur) {
    if (visible.has(cur)) return cur;
    cur = g.parent.get(cur);
  }
  return null;
}

export function styleOf(prov: Record<Provenance, number>, count: number): EdgeStyle {
  if (prov.static === count) return 'static';
  if (prov.static === 0 && prov.observed === 0) return 'inferred';
  return 'mixed';
}

export function aggregate(g: GraphIndex, visible: Set<string>, provenance: Set<Provenance> = ALL_PROVENANCE()) {
  const dropped: Dropped = { contains: 0, reads: 0, external_target: 0, same_node: 0, hidden: 0, filtered_provenance: 0 };
  const groups = new Map<string, { kind: string; from: string; to: string; idx: number[] }>();
  for (const i of g.liveEdges) {
    const e = g.doc.edges[i];
    if (e.kind === 'contains') { dropped.contains++; continue; }
    if (e.kind === 'reads') { dropped.reads++; continue; } // context overlay only, never drawn on the map
    if (g.node(e.to)!.kind === 'external' || g.node(e.from)!.kind === 'external') { dropped.external_target++; continue; }
    if (!provenance.has(e.provenance)) { dropped.filtered_provenance++; continue; }
    const a = nearestVisible(g, e.from, visible);
    const b = nearestVisible(g, e.to, visible);
    if (a === null || b === null) { dropped.hidden++; continue; }
    if (a === b) { dropped.same_node++; continue; }
    const key = `${a}\u0000${b}\u0000${e.kind}`;
    const grp = groups.get(key);
    if (grp) grp.idx.push(i);
    else groups.set(key, { kind: e.kind, from: a, to: b, idx: [i] });
  }
  const edges: AggregatedEdge[] = [];
  let underlyingTotal = 0;
  const ordered = [...groups.values()].sort((x, y) => cmp(x.from, y.from) || cmp(x.to, y.to) || cmp(x.kind, y.kind));
  for (const { kind, from, to, idx } of ordered) {
    const prov = Object.fromEntries(PROVENANCES.map((p) => [p, 0])) as Record<Provenance, number>;
    for (const i of idx) prov[g.doc.edges[i].provenance]++;
    underlyingTotal += idx.length;
    edges.push({
      id: `${kind}|${from}|${to}`, // same id scheme as the server
      from,
      to,
      kind,
      count: idx.length,
      provenance: prov,
      style: styleOf(prov, idx.length),
      underlying: idx.map((i) => g.underlying(i)),
    });
  }
  return { edges, underlyingTotal, dropped };
}

export function project(g: GraphIndex, view: ViewState): Projection {
  const { visible, pinned } = visibleNodes(g, view);
  return { visible, pinned, ...aggregate(g, visible, view.filters.provenance) };
}

/** Collapse a file: also drop focus on anything inside it. */
export function collapseFile(g: GraphIndex, view: ViewState, fileId: string): ViewState {
  const expandedFiles = new Set(view.expandedFiles);
  expandedFiles.delete(fileId);
  const focused = new Set([...view.focused].filter((id) => g.fileOf(id) !== fileId));
  return { ...view, expandedFiles, focused };
}

/** Code-unit order, matching the server's byte order for the ids we produce. */
function cmp(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}
