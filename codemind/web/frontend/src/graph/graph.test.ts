import { describe, expect, it } from 'vitest';

import graphJson from '../__fixtures__/example-graph.json';
import fileEdgesJson from '../__fixtures__/example-file-edges.json';
import { edgeLabel, toFlow, type MapNode } from './flow';
import { applyLayout, computeLayout } from './layout';
import { edgeId, GraphIndex } from './model';
import {
  aggregate,
  collapseFile,
  emptyView,
  project,
  styleOf,
  type ViewState,
} from './projection';
import { search } from './search';
import { sha1Hex } from './sha1';
import type { FileEdgesResponse, GraphDoc, Provenance } from './types';

const doc = graphJson as unknown as GraphDoc;
const serverFileEdges = fileEdgesJson as unknown as FileEdgesResponse;
const g = new GraphIndex(doc);

const MAIN = 'python:app/main.py';
const MODELS = 'python:app/models.py';
const UTILS = 'python:app/utils.py';
const TEST = 'python:tests/test_utils.py';

function view(patch: Partial<ViewState> = {}): ViewState {
  return { ...emptyView(), ...patch };
}

function nonContainsTotal() {
  return doc.edges.filter((e) => e.kind !== 'contains' && e.kind !== 'reads').length;
}

// ------------------------------------------------------------------ sha1 / ids

describe('sha1 and edge ids', () => {
  it('matches Python hashlib', () => {
    expect(sha1Hex('')).toBe('da39a3ee5e6b4b0d3255bfef95601890afd80709');
    expect(sha1Hex('python:a.py|python:b.py|calls|a.py:2')).toBe('b28696e93a35fff7c89a9a823f32d7fe95b39687');
    expect(sha1Hex('héllo|日本')).toBe('0821bfa918527a95309dbbc840ea97a1674ebb71');
    expect(sha1Hex('a'.repeat(1000))).toBe('291e9a6c66994949b57ba5e650361e98fc36b1ba');
  });

  it('edge ids equal the server ids', () => {
    const serverIds = new Set(serverFileEdges.edges.flatMap((e) => e.underlying.map((u) => u.edge_id)));
    const ours = new Set(doc.edges.map(edgeId));
    for (const id of serverIds) expect(ours.has(id)).toBe(true);
  });
});

// ------------------------------------------------------------------ projection

describe('projection, collapsed (file level)', () => {
  const p = project(g, view());

  it('shows one node per file', () => {
    expect([...p.visible].sort()).toEqual([MAIN, 'python:app/__init__.py', MODELS, UTILS, TEST].sort());
  });

  it('is identical to the server aggregation', () => {
    expect(p.edges).toEqual(serverFileEdges.edges);
    expect(p.underlyingTotal).toBe(serverFileEdges.totals.underlying_edges);
    expect(p.dropped.external_target).toBe(serverFileEdges.totals.dropped.external_target);
    expect(p.dropped.same_node).toBe(serverFileEdges.totals.dropped.same_file);
  });

  it('collapses several calls into one edge with every underlying id and site', () => {
    const calls = p.edges.find((e) => e.from === MAIN && e.to === MODELS && e.kind === 'calls')!;
    expect(calls.count).toBe(2);
    expect(calls.underlying.map((u) => u.to).sort()).toEqual(['python:app/models.py::Circle', 'python:app/models.py::Circle.describe']);
    expect(calls.underlying.every((u) => u.site?.file === 'app/main.py')).toBe(true);
    expect(calls.provenance).toEqual({ static: 1, inferred: 1, observed: 0 });
    expect(calls.style).toBe('mixed');
  });

  it('turns an import into a file-level import edge', () => {
    const imp = p.edges.find((e) => e.from === MAIN && e.to === UTILS && e.kind === 'imports')!;
    expect(imp).toMatchObject({ count: 1, style: 'static' });
  });

  it('never creates an edge without underlying edges, and conserves counts', () => {
    for (const e of p.edges) {
      expect(e.underlying.length).toBe(e.count);
      expect(e.count).toBeGreaterThan(0);
      expect(e.provenance.static + e.provenance.inferred + e.provenance.observed).toBe(e.count);
    }
    const d = p.dropped;
    expect(p.underlyingTotal + d.external_target + d.same_node + d.hidden + d.filtered_provenance).toBe(nonContainsTotal());
  });

  it('has no file-level edge to an external node', () => {
    for (const e of p.edges) expect(g.node(e.to)!.kind).toBe('file');
  });
});

describe('projection, expanded', () => {
  const p = project(g, view({ expandedFiles: new Set([MAIN]) }));

  it('reveals the functions of the expanded file', () => {
    for (const fn of ['build_report', 'run_by_name', 'dispatch', 'main']) expect(p.visible.has(`${MAIN}::${fn}`)).toBe(true);
    expect(p.visible.has(MAIN)).toBe(true); // the file stays as the group
  });

  it('keeps aggregated edges consistent with the function-level edges shown', () => {
    const fromBuild = p.edges.filter((e) => e.from === `${MAIN}::build_report`);
    expect(fromBuild.map((e) => [e.to, e.kind, e.count])).toEqual([
      [MODELS, 'calls', 2],
      [UTILS, 'calls', 1],
    ]);
    // same-file call is now visible between functions
    expect(p.edges.some((e) => e.from === `${MAIN}::dispatch` && e.to === `${MAIN}::build_report`)).toBe(true);
    // file-level imports remain attached to the file
    expect(p.edges.some((e) => e.from === MAIN && e.to === UTILS && e.kind === 'imports')).toBe(true);
    // the dispatch-table call is inferred
    const dispatch = p.edges.find((e) => e.from === `${MAIN}::dispatch`)!;
    expect(dispatch.style).toBe('inferred');
  });

  it('conserves counts in every state', () => {
    for (const state of [
      view({ expandedFiles: new Set([MAIN, MODELS, UTILS, TEST]) }),
      view({ focused: new Set([`${UTILS}::slugify`]) }),
      view({ expandedFiles: new Set([MODELS]), focused: new Set([`${MAIN}::main`]) }),
    ]) {
      const q = project(g, state);
      const d = q.dropped;
      expect(q.underlyingTotal + d.external_target + d.same_node + d.hidden + d.filtered_provenance).toBe(nonContainsTotal());
    }
  });
});

describe('focus (expand a function)', () => {
  const state = view({ focused: new Set([`${UTILS}::slugify`]) });
  const p = project(g, state);

  it('shows only direct callers and callees', () => {
    expect(p.visible.has(`${UTILS}::slugify`)).toBe(true);
    expect([...p.pinned].sort()).toEqual([`${MAIN}::build_report`, `${UTILS}::normalize`, `${TEST}::test_slugify`].sort());
    expect(p.visible.has(`${MAIN}::main`)).toBe(false); // caller of a caller is not shown
  });

  it('is removed when its file collapses', () => {
    const next = collapseFile(g, { ...state, expandedFiles: new Set([UTILS]) }, UTILS);
    expect(next.focused.size).toBe(0);
  });
});

describe('filters', () => {
  it('provenance filter drops inferred edges and recounts', () => {
    const p = project(g, view({ filters: { ...emptyView().filters, provenance: new Set<Provenance>(['static']) } }));
    const calls = p.edges.find((e) => e.from === MAIN && e.to === MODELS && e.kind === 'calls')!;
    expect(calls).toMatchObject({ count: 1, style: 'static' });
    expect(p.dropped.filtered_provenance).toBeGreaterThan(0);
  });

  it('path filter hides files and their edges', () => {
    const p = project(g, view({ filters: { ...emptyView().filters, path: 'app/' } }));
    expect(p.visible.has(TEST)).toBe(false);
    expect(p.edges.some((e) => e.from === TEST)).toBe(false);
    expect(p.dropped.hidden).toBeGreaterThan(0);
  });

  it('language filter hides everything of other languages', () => {
    const p = project(g, view({ filters: { ...emptyView().filters, languages: new Set(['rust']) } }));
    expect(p.visible.size).toBe(0);
    expect(p.edges).toEqual([]);
  });
});

describe('styleOf', () => {
  it('classifies provenance mixes', () => {
    expect(styleOf({ static: 3, inferred: 0, observed: 0 }, 3)).toBe('static');
    expect(styleOf({ static: 0, inferred: 2, observed: 0 }, 2)).toBe('inferred');
    expect(styleOf({ static: 1, inferred: 1, observed: 0 }, 2)).toBe('mixed');
  });

  it('aggregate never returns empty groups', () => {
    const r = aggregate(g, new Set([MAIN, MODELS]));
    for (const e of r.edges) expect(e.count).toBeGreaterThan(0);
  });
});

// ------------------------------------------------------------------ React Flow transformation

describe('toFlow', () => {
  it('collapsed: one file node per file, provenance-styled edges', () => {
    const state = view();
    const { nodes, edges } = toFlow(g, project(g, state), state);
    expect(nodes.every((n) => n.type === 'file' && !n.parentId)).toBe(true);
    expect(nodes).toHaveLength(5);
    const mixed = edges.find((e) => e.source === MAIN && e.target === MODELS && e.data!.agg.kind === 'calls')!;
    expect(mixed.type).toBe('agg');
    expect(mixed.className).toContain('edge-mixed');
    expect(mixed.data!.dashed).toBe(true);
    expect(mixed.data!.label).toBe('calls ×2 · 1 inferred');
    const plain = edges.find((e) => e.source === MAIN && e.target === UTILS && e.data!.agg.kind === 'imports')!;
    expect(plain.className).toContain('edge-static');
    expect(plain.data!.dashed).toBe(false);
    expect(plain.data!.label).toBeNull();
  });

  it('expanded: file and class become groups with nested children, parents first', () => {
    const state = view({ expandedFiles: new Set([MODELS]) });
    const { nodes } = toFlow(g, project(g, state), state);
    const byId = new Map(nodes.map((n) => [n.id, n]));
    expect(byId.get(MODELS)!.type).toBe('fileGroup');
    expect(byId.get(`${MODELS}::Circle`)).toMatchObject({ type: 'classGroup', parentId: MODELS });
    expect(byId.get(`${MODELS}::Circle.area`)).toMatchObject({ type: 'symbol', parentId: `${MODELS}::Circle` });
    const index = new Map(nodes.map((n, i) => [n.id, i]));
    for (const n of nodes) if (n.parentId) expect(index.get(n.parentId)!).toBeLessThan(index.get(n.id)!);
  });

  it('focus: neighbours appear pinned inside partial file groups', () => {
    const state = view({ focused: new Set([`${UTILS}::slugify`]) });
    const { nodes, edges } = toFlow(g, project(g, state), state);
    const byId = new Map(nodes.map((n) => [n.id, n]));
    expect(byId.get(MAIN)!.type).toBe('fileGroup');
    expect(byId.get(MAIN)!.data.expanded).toBe(false);
    expect(byId.get(`${MAIN}::build_report`)!.data.pinned).toBe(true);
    expect(byId.get(`${UTILS}::slugify`)!.data.focused).toBe(true);
    expect(edges.some((e) => e.source === `${MAIN}::build_report` && e.target === `${UTILS}::slugify`)).toBe(true);
  });

  it('gives parallel edges between the same files distinct lanes', () => {
    const state = view();
    const { edges } = toFlow(g, project(g, state), state);
    const pair = edges.filter((e) => e.source === MAIN && e.target === MODELS);
    expect(pair).toHaveLength(2);
    expect(new Set(pair.map((e) => e.data!.lane)).size).toBe(2);
    const single = edges.filter((e) => e.source === TEST && e.target === UTILS);
    expect(single.map((e) => e.data!.lane).sort()).toEqual([-0.5, 0.5]);
  });

  it('labels inferred edges and leaves single static edges unlabelled', () => {
    const base = { id: 'x', from: 'a', to: 'b', kind: 'calls', underlying: [] };
    expect(edgeLabel({ ...base, count: 1, provenance: { static: 1, inferred: 0, observed: 0 }, style: 'static' })).toBeNull();
    expect(edgeLabel({ ...base, count: 3, provenance: { static: 3, inferred: 0, observed: 0 }, style: 'static' })).toBe('calls ×3');
    expect(edgeLabel({ ...base, count: 1, provenance: { static: 0, inferred: 1, observed: 0 }, style: 'inferred' })).toBe('calls · inferred');
  });
});

describe('layout', () => {
  it('places every node and keeps children inside their group', async () => {
    const state = view({ expandedFiles: new Set([MODELS, MAIN]) });
    const flow = toFlow(g, project(g, state), state);
    const placed: MapNode[] = applyLayout(flow.nodes, await computeLayout(flow.nodes, flow.edges));
    const byId = new Map(placed.map((n) => [n.id, n]));
    for (const n of placed) {
      if (!n.parentId) continue;
      const parent = byId.get(n.parentId)!;
      expect(n.position.x).toBeGreaterThanOrEqual(0);
      expect(n.position.y).toBeGreaterThan(0);
      expect(n.position.x + (n.width ?? 0)).toBeLessThanOrEqual(parent.width!);
      expect(n.position.y + (n.height ?? 0)).toBeLessThanOrEqual(parent.height!);
    }
  });
});

describe('search', () => {
  it('finds functions and files by name, best match first', () => {
    expect(search(g, 'slugify')[0].node.id).toBe(`${UTILS}::slugify`);
    expect(search(g, 'models')[0].node.id).toBe(MODELS);
    expect(search(g, 'zzz')).toEqual([]);
    expect(search(g, 'area').map((h) => h.node.id)).toContain(`${MODELS}::Circle.area`);
  });
});
