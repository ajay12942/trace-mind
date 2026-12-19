// Error mapping and context slice -> map highlights. Pure functions, unit tested.
//
// Two separate layers, never merged:
//   mapping layer : mapped nodes (certainty badge/ring) and the call path (thick edges)
//   slice layer   : slice items (tinted halo) and their relationships, toggled on its own

import type { Certainty, CtxEdge, Mapping, Slice } from '../api';
import type { GraphIndex } from '../graph/model';
import type { AggregatedEdge, Site } from '../graph/types';

const RANK: Record<Certainty, number> = { direct: 0, selected: 1, symbol: 2, candidate: 3 };
const CANDIDATE_FOCUS = 3; // same as the engine's slice focus

/** Strongest certainty per mapped node. */
export function certaintyByNode(m: Mapping | null): Map<string, Certainty> {
  const out = new Map<string, Certainty>();
  for (const x of m?.matches ?? []) {
    const prev = out.get(x.node);
    if (!prev || RANK[x.certainty] < RANK[prev]) out.set(x.node, x.certainty);
  }
  return out;
}

/** Nodes the map should bring into view: what the slice focuses on. */
export function focusNodes(m: Mapping | null): string[] {
  if (!m) return [];
  const firm = m.matches.filter((x) => x.certainty !== 'candidate').map((x) => x.node);
  const cands = m.matches.filter((x) => x.certainty === 'candidate').slice(0, CANDIDATE_FOCUS).map((x) => x.node);
  return [...new Set([...firm, ...cands])];
}

export function sliceNodes(s: Slice | null): Set<string> {
  return new Set((s?.items ?? []).map((i) => i.node).filter((n): n is string => !!n));
}

/** File ids to expand so the highlighted functions are on the map. */
export function filesToExpand(g: GraphIndex, m: Mapping | null, s: Slice | null, showSlice: boolean): string[] {
  const ids = [...focusNodes(m), ...(m?.call_path.steps.flatMap((st) => [st.from, st.to]) ?? [])];
  if (showSlice) ids.push(...sliceNodes(s));
  const files = new Set<string>();
  for (const id of ids) {
    const n = g.node(id);
    if (!n || n.kind === 'file' || n.kind === 'external') continue;
    const f = g.fileOf(id);
    if (f) files.add(f);
  }
  return [...files].sort();
}

const siteKey = (s: Site | null) => (s ? `${s.file}:${s.line}` : '');
const edgeKey = (e: { from: string; to: string; kind: string; site: Site | null }) =>
  `${e.kind}|${e.from}|${e.to}|${siteKey(e.site)}`;

export function edgeKeys(edges: CtxEdge[]): Set<string> {
  return new Set(edges.map(edgeKey));
}

export function callPathKeys(m: Mapping | null): Set<string> {
  return edgeKeys((m?.call_path.steps ?? []).map((s) => s.edge));
}

/** True if a map edge carries at least one of the given graph edges. */
export function carries(agg: AggregatedEdge, keys: Set<string>): boolean {
  return keys.size > 0 && agg.underlying.some((u) => keys.has(edgeKey(u)));
}

export interface NodeMark {
  certainty?: Certainty;
  /** A collapsed container standing in for highlighted nodes inside it. */
  contains?: boolean;
  inSlice?: boolean;
}

/**
 * Marks for the nodes currently on the map. `visibleFor` maps any node to the map
 * node that stands for it (itself or its nearest visible container).
 */
export function nodeMarks(
  m: Mapping | null,
  s: Slice | null,
  showSlice: boolean,
  visibleFor: (id: string) => string | null,
): Map<string, NodeMark> {
  const marks = new Map<string, NodeMark>();
  const get = (id: string) => {
    let mk = marks.get(id);
    if (!mk) marks.set(id, (mk = {}));
    return mk;
  };
  for (const [id, cert] of certaintyByNode(m)) {
    const v = visibleFor(id);
    if (!v) continue;
    if (v === id) get(v).certainty = cert;
    else get(v).contains = true;
  }
  if (showSlice) {
    for (const id of sliceNodes(s)) {
      const v = visibleFor(id);
      if (v) get(v).inSlice = true;
    }
  }
  return marks;
}
