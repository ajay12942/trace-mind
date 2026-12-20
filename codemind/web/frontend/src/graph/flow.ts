// Projection -> React Flow nodes and edges (positions come from layout.ts).

import type { Edge, Node } from '@xyflow/react';
import { MarkerType } from '@xyflow/react';

import type { GraphIndex } from './model';
import type { Projection, ViewState } from './projection';
import type { NodeMark } from '../context/overlay';
import type { AggregatedEdge, GNode, RuntimeStatus } from './types';

export type MapNodeType = 'file' | 'fileGroup' | 'classGroup' | 'symbol';

export type MapNodeData = {
  gnode: GNode;
  label: string;
  sublabel: string;
  expanded: boolean;
  focused: boolean;
  pinned: boolean;
  entry: boolean;
  counts: { functions: number; classes: number } | null;
  /** Extension point for the runtime overlay; always undefined in Phase 2. */
  status?: RuntimeStatus;
  /** Phase 3 context overlay (error mapping certainty, slice membership); set by App. */
  ctx?: NodeMark;
  /** Phase 4 agent overlay: returned to the agent in full, shown as relevant, or a container of either. */
  agent?: 'full' | 'relevant' | 'contains';
  [key: string]: unknown;
};

export type MapEdgeData = {
  agg: AggregatedEdge;
  label: string | null;
  dashed: boolean;
  /** Signed lane for edges sharing the same two endpoints (0 = centre). */
  lane: number;
  [key: string]: unknown;
};

export type MapNode = Node<MapNodeData, MapNodeType>;
export type MapEdge = Edge<MapEdgeData, 'agg'>;

/** Handle id on group nodes for edges to/from their own contents. */
export const INNER_HANDLE = 'inner';

export const SIZES = {
  file: { width: 236, height: 64 },
  symbol: { width: 214, height: 40 },
  groupPadding: { top: 44, left: 14, bottom: 14, right: 14 },
};

/** Label drawn on an aggregated edge. Static single edges stay unlabelled. */
export function edgeLabel(a: AggregatedEdge): string | null {
  const times = a.count > 1 ? ` ×${a.count}` : '';
  if (a.style === 'static') return times ? `${a.kind}${times}` : null;
  if (a.style === 'inferred') return `${a.kind}${times} · inferred`;
  return `${a.kind}${times} · ${a.provenance.inferred} inferred`;
}

function visibleParent(g: GraphIndex, id: string, visible: Set<string>): string | undefined {
  for (const a of g.ancestors(id)) if (visible.has(a)) return a;
  return undefined;
}

function fileCounts(g: GraphIndex, fileId: string) {
  let functions = 0;
  let classes = 0;
  const stack = [fileId];
  while (stack.length) {
    const id = stack.pop()!;
    for (const c of g.childrenOf(id)) {
      if (c.kind === 'function') functions++;
      else if (c.kind === 'class') classes++;
      stack.push(c.id);
    }
  }
  return { functions, classes };
}

function dirOf(path: string | null): string {
  if (!path) return '';
  const i = path.lastIndexOf('/');
  return i < 0 ? '' : path.slice(0, i + 1);
}

export function toFlow(g: GraphIndex, proj: Projection, view: ViewState): { nodes: MapNode[]; edges: MapEdge[] } {
  const parentOf = new Map<string, string | undefined>();
  const hasVisibleChild = new Set<string>();
  for (const id of proj.visible) {
    const p = visibleParent(g, id, proj.visible);
    parentOf.set(id, p);
    if (p) hasVisibleChild.add(p);
  }
  const depth = (id: string) => {
    let d = 0;
    for (let p = parentOf.get(id); p; p = parentOf.get(p)) d++;
    return d;
  };
  const ordered = [...proj.visible].sort((a, b) => depth(a) - depth(b) || (a < b ? -1 : a > b ? 1 : 0));

  const nodes: MapNode[] = ordered.map((id) => {
    const n = g.node(id)!;
    const isGroup = hasVisibleChild.has(id);
    const type: MapNodeType =
      n.kind === 'file' ? (isGroup ? 'fileGroup' : 'file') : isGroup ? 'classGroup' : 'symbol';
    const label = n.kind === 'file' ? (n.file ?? n.name).split('/').pop()! : n.name;
    const sublabel =
      n.kind === 'file' ? dirOf(n.file) : n.kind === 'class' ? 'class' : (n.signature ?? n.kind);
    const node: MapNode = {
      id,
      type,
      position: { x: 0, y: 0 },
      data: {
        gnode: n,
        label,
        sublabel,
        expanded: n.kind === 'file' ? view.expandedFiles.has(id) : false,
        focused: view.focused.has(id),
        pinned: proj.pinned.has(id),
        entry: n.kind === 'file' ? g.hasEntryPoint(id) : n.entry_point,
        counts: n.kind === 'file' ? fileCounts(g, id) : null,
      },
      draggable: true,
      connectable: false,
    };
    const parent = parentOf.get(id);
    if (parent) {
      node.parentId = parent;
      node.extent = 'parent';
    }
    if (type === 'file') Object.assign(node, SIZES.file);
    if (type === 'symbol') Object.assign(node, SIZES.symbol);
    return node;
  });

  const lanes = assignLanes(proj.edges);
  const isAncestor = (a: string, b: string) => {
    for (let p = parentOf.get(b); p; p = parentOf.get(p)) if (p === a) return true;
    return false;
  };
  const edges: MapEdge[] = proj.edges.map((a) => ({
    id: a.id,
    source: a.from,
    target: a.to,
    // an edge between a group and something inside it uses the group's inner handle
    ...(isAncestor(a.from, a.to) ? { sourceHandle: INNER_HANDLE } : {}),
    ...(isAncestor(a.to, a.from) ? { targetHandle: INNER_HANDLE } : {}),
    type: 'agg',
    className: `edge edge-${a.style} kind-${a.kind}`,
    markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
    data: { agg: a, label: edgeLabel(a), dashed: a.style !== 'static', lane: lanes.get(a.id) ?? 0 },
  }));
  return { nodes, edges };
}

/**
 * Edges between the same two nodes (either direction) would be drawn on top of
 * each other; give each a distinct lane so every one stays visible.
 */
export function assignLanes(edges: AggregatedEdge[]): Map<string, number> {
  const groups = new Map<string, AggregatedEdge[]>();
  for (const e of edges) {
    const key = e.from < e.to ? `${e.from}\u0000${e.to}` : `${e.to}\u0000${e.from}`;
    const list = groups.get(key) ?? [];
    list.push(e);
    groups.set(key, list);
  }
  const lanes = new Map<string, number>();
  for (const list of groups.values()) {
    list.forEach((e, i) => {
      const lane = i - (list.length - 1) / 2;
      // lanes are measured in the canonical direction so opposite edges separate too
      lanes.set(e.id, e.from < e.to ? lane : -lane);
    });
  }
  return lanes;
}
