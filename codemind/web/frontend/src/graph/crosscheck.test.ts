// Cross-check: the TypeScript projection (what the map draws) against the Rust
// server's /api/file-edges, on real graphs captured from a running server.
//
// The pairs are produced by codemind/tests/test_crosscheck.py, which serves each
// project, saves <name>-graph.json and <name>-file-edges.json into a folder and
// runs this file with CODEMIND_CROSSCHECK_DIR pointing at it. Without that
// variable the suite is skipped (the committed example fixture is checked in
// graph.test.ts).
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

import { GraphIndex } from './model';
import { emptyView, project } from './projection';
import type { AggregatedEdge, FileEdgesResponse, GraphDoc } from './types';

const dir = process.env.CODEMIND_CROSSCHECK_DIR;
const names = dir
  ? fs.readdirSync(dir).filter((f) => f.endsWith('-graph.json')).map((f) => f.slice(0, -'-graph.json'.length)).sort()
  : [];

const read = <T>(f: string): T => JSON.parse(fs.readFileSync(path.join(dir!, f), 'utf8')) as T;
const key = (e: AggregatedEdge) => `${e.kind}|${e.from}|${e.to}`;

describe.skipIf(!dir)('TypeScript projection = Rust aggregation (live server output)', () => {
  it('found graphs to compare', () => {
    expect(names.length).toBeGreaterThan(0);
  });

  for (const name of names) {
    describe(name, () => {
      const doc = read<GraphDoc>(`${name}-graph.json`);
      const server = read<FileEdgesResponse>(`${name}-file-edges.json`);
      const g = new GraphIndex(doc);
      const p = project(g, emptyView());
      const ts = new Map(p.edges.map((e) => [key(e), e]));
      const rs = new Map(server.edges.map((e) => [key(e), e]));

      it('same source graph: the projection uses every non-contains edge exactly once', () => {
        const nonContains = doc.edges.filter((e) => e.kind !== 'contains' && e.kind !== 'reads').length;
        const d = p.dropped;
        expect(p.underlyingTotal + d.external_target + d.same_node + d.hidden + d.filtered_provenance).toBe(nonContains);
        expect(d.hidden + d.filtered_provenance).toBe(0);
      });

      it('same file-level relationships (from, to, kind)', () => {
        expect([...ts.keys()].sort()).toEqual([...rs.keys()].sort());
      });

      it('same aggregated counts and provenance breakdown', () => {
        for (const [k, r] of rs) {
          const t = ts.get(k)!;
          expect({ k, count: t.count, provenance: t.provenance }).toEqual({ k, count: r.count, provenance: r.provenance });
        }
      });

      it('same static / inferred / mixed classification', () => {
        for (const [k, r] of rs) expect({ k, style: ts.get(k)!.style }).toEqual({ k, style: r.style });
      });

      it('same underlying relationship ids (and the same edges behind them)', () => {
        for (const [k, r] of rs) {
          const t = ts.get(k)!;
          expect({ k, ids: t.underlying.map((u) => u.edge_id) }).toEqual({ k, ids: r.underlying.map((u) => u.edge_id) });
          expect(t.underlying).toEqual(r.underlying);
        }
      });

      it('same totals and drop counts', () => {
        expect(p.underlyingTotal).toBe(server.totals.underlying_edges);
        expect(p.edges.length).toBe(server.totals.aggregated_edges);
        expect(p.dropped.external_target).toBe(server.totals.dropped.external_target);
        expect(p.dropped.same_node).toBe(server.totals.dropped.same_file);
      });

      it('every underlying id names a real edge of the source graph with matching endpoints', () => {
        const byId = new Map(g.edgeIds.map((id, i) => [id, doc.edges[i]]));
        for (const e of server.edges) {
          for (const u of e.underlying) {
            const src = byId.get(u.edge_id);
            expect(src, u.edge_id).toBeDefined();
            expect([src!.from, src!.to, src!.kind, src!.provenance]).toEqual([u.from, u.to, u.kind, u.provenance]);
            expect(g.fileOf(u.from)).toBe(e.from);
            expect(g.fileOf(u.to)).toBe(e.to);
          }
        }
      });

      it('the whole response is identical', () => {
        expect(p.edges).toEqual(server.edges);
      });
    });
  }
});
