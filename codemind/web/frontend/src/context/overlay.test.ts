import { describe, expect, it } from 'vitest';

import type { Mapping, Slice } from '../api';
import { GraphIndex } from '../graph/model';
import type { AggregatedEdge, GraphDoc } from '../graph/types';
import doc from '../__fixtures__/example-graph.json';
import { callPathKeys, carries, certaintyByNode, edgeKeys, filesToExpand, focusNodes, nodeMarks } from './overlay';

const g = new GraphIndex(doc as unknown as GraphDoc);
const MAIN = 'python:app/main.py::main';
const BUILD = 'python:app/main.py::build_report';
const step = {
  from: MAIN, to: BUILD, frames: [0, 1],
  edge: { from: MAIN, to: BUILD, kind: 'calls', provenance: 'static' as const, site: { file: 'app/main.py', line: 30 } },
};

function mapping(matches: Mapping['matches'], steps = [step]): Mapping {
  return {
    engine_version: '0.1', input: { mode: 'traceback', language: 'python' }, exception: null, frames: [],
    matches, unmatched: [], call_path: { steps, gaps: [] },
  };
}
const m = (node: string, certainty: Mapping['matches'][0]['certainty'], score: number | null = null) =>
  ({ node, kind: 'function', name: node, certainty, score, ref: null, evidence: [], warnings: [] });

describe('context overlay', () => {
  it('keeps the strongest certainty per node', () => {
    const c = certaintyByNode(mapping([m(MAIN, 'symbol'), m(MAIN, 'direct'), m(BUILD, 'candidate', 0.4)]));
    expect(c.get(MAIN)).toBe('direct');
    expect(c.get(BUILD)).toBe('candidate');
  });

  it('focuses on firm matches and only the top three candidates', () => {
    const cands = ['a', 'b', 'c', 'd'].map((x) => m(`python:app/utils.py::${x}`, 'candidate', 0.5));
    expect(focusNodes(mapping(cands, []))).toHaveLength(3);
  });

  it('expands the files of mapped functions, and of slice items only when the overlay is on', () => {
    const map = mapping([m(MAIN, 'direct')], []);
    const slice = { items: [{ node: 'python:app/utils.py::slugify' }] } as unknown as Slice;
    expect(filesToExpand(g, map, slice, false)).toEqual(['python:app/main.py']);
    expect(filesToExpand(g, map, slice, true)).toEqual(['python:app/main.py', 'python:app/utils.py']);
  });

  it('marks call-path edges by the exact underlying graph edge (site included)', () => {
    const keys = callPathKeys(mapping([m(MAIN, 'direct')]));
    const agg = (line: number) => ({
      underlying: [{ edge_id: 'x', from: MAIN, to: BUILD, kind: 'calls', provenance: 'static', site: { file: 'app/main.py', line } }],
    }) as unknown as AggregatedEdge;
    expect(carries(agg(30), keys)).toBe(true);
    expect(carries(agg(31), keys)).toBe(false);
    expect(carries(agg(30), edgeKeys([]))).toBe(false);
  });

  it('keeps mapping and slice as separate layers', () => {
    const map = mapping([m(MAIN, 'direct')], []);
    const slice = { items: [{ node: MAIN }, { node: BUILD }] } as unknown as Slice;
    const visible = (id: string) => (id === BUILD ? 'python:app/main.py' : id); // BUILD hidden inside its file
    const off = nodeMarks(map, slice, false, visible);
    expect(off.get(MAIN)).toEqual({ certainty: 'direct' });
    expect(off.has('python:app/main.py')).toBe(false);
    const on = nodeMarks(map, slice, true, visible);
    expect(on.get(MAIN)).toEqual({ certainty: 'direct', inSlice: true });
    expect(on.get('python:app/main.py')).toEqual({ inSlice: true });
  });

  it('marks a collapsed container that holds mapped nodes', () => {
    const marks = nodeMarks(mapping([m(BUILD, 'direct')], []), null, false, () => 'python:app/main.py');
    expect(marks.get('python:app/main.py')).toEqual({ contains: true });
  });
});
