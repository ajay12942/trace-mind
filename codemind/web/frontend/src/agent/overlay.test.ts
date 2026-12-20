import { describe, expect, it } from 'vitest';

import type { CallEntry, SessionDetail } from '../api';
import { agentMarks, agentNodes, callNodes, inputSummary, shortNode } from './overlay';

const detail = {
  inspected: [{ node: 'python:a.py::f', seq: 1 }, { node: 'python:b.py::g', seq: 3 }],
  relevant: [{ node: 'python:a.py::h', seq: 2 }, { node: 'python:a.py::f', seq: 2 }],
} as unknown as SessionDetail;

describe('agent overlay', () => {
  it('collects full and relevant nodes; full wins', () => {
    const { full, relevant } = agentNodes(detail);
    expect([...full].sort()).toEqual(['python:a.py::f', 'python:b.py::g']);
    expect([...relevant]).toEqual(['python:a.py::h']);
  });

  it('limits to calls up to a sequence number', () => {
    const { full, relevant } = agentNodes(detail, 2);
    expect([...full]).toEqual(['python:a.py::f']);
    expect([...relevant]).toEqual(['python:a.py::h']);
  });

  it('nothing for no session', () => {
    const { full, relevant } = agentNodes(null);
    expect(full.size + relevant.size).toBe(0);
  });

  it('per-call nodes exclude full from relevant', () => {
    const c = { returned: { full: ['x'], relevant: ['x', 'y'] } } as unknown as CallEntry;
    const { full, relevant } = callNodes(c);
    expect([...full]).toEqual(['x']);
    expect([...relevant]).toEqual(['y']);
  });

  it('marks visible nodes and containers, strongest first', () => {
    const vis = (id: string) => (id === 'python:a.py::f' ? id : id.startsWith('python:a.py') ? 'python:a.py' : null);
    const m = agentMarks({ full: new Set(['python:a.py::f']), relevant: new Set(['python:a.py::h', 'python:z.py::q']) }, vis);
    expect(m.get('python:a.py::f')).toBe('full');
    expect(m.get('python:a.py')).toBe('contains');
    expect(m.has('python:z.py::q')).toBe(false);
  });

  it('formats inputs and node ids', () => {
    expect(inputSummary({ kind: 'error', task: 'x'.repeat(200) }, 30)).toHaveLength(30);
    expect(shortNode('python:pkg/server.py::create_folder')).toBe('pkg/server.py::create_folder');
  });
});
