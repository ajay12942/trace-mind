import { describe, expect, it } from 'vitest';
import hljs from 'highlight.js/lib/common';

import graphJson from '../__fixtures__/example-graph.json';
import { GraphIndex } from '../graph/model';
import type { FileEntry } from '../api';
import type { GraphDoc } from '../graph/types';
import { grammarCandidates, highlightLines } from './highlight';
import { buildTree, callSiteMarks, escapeHtml, graphFileCount, innermostAt, nodeLines, splitHighlighted, splitLines } from './lines';

const g = new GraphIndex(graphJson as unknown as GraphDoc);
const MODELS = 'python:app/models.py';
const MAIN = 'python:app/main.py';

describe('splitLines (same numbering as the server and the parser)', () => {
  it('splits on \\n only and drops a trailing \\r and the final empty line', () => {
    expect(splitLines('a\r\nb\nc\n')).toEqual(['a', 'b', 'c']);
    expect(splitLines('a\n\nb')).toEqual(['a', '', 'b']);
    expect(splitLines('')).toEqual([]);
    expect(splitLines('x\ry\n')).toEqual(['x\ry']); // a lone \r is not a line break
  });
});

describe('splitHighlighted', () => {
  it('closes and reopens spans that cross line breaks', () => {
    const html = 'a<span class="s">"x\ny\nz"</span>b\nc';
    expect(splitHighlighted(html)).toEqual([
      'a<span class="s">"x</span>',
      '<span class="s">y</span>',
      '<span class="s">z"</span>b',
      'c',
    ]);
  });

  it('handles nested spans', () => {
    const html = '<span class="a">1<span class="b">2\n3</span>4\n5</span>';
    expect(splitHighlighted(html)).toEqual([
      '<span class="a">1<span class="b">2</span></span>',
      '<span class="a"><span class="b">3</span>4</span>',
      '<span class="a">5</span>',
    ]);
  });

  it('keeps one entry per source line on real highlighter output (multi-line docstring)', () => {
    const src = 'def f():\n    """doc\n    more"""\n    return 1\n';
    const lines = splitLines(src);
    const out = splitHighlighted(hljs.highlight(lines.join('\n'), { language: 'python' }).value);
    expect(out).toHaveLength(lines.length);
    for (const l of out) {
      const opens = (l.match(/<span/g) ?? []).length;
      expect((l.match(/<\/span>/g) ?? []).length).toBe(opens);
    }
    // Stripping tags gives back the escaped source, line by line.
    expect(out.map((l) => l.replace(/<[^>]+>/g, ''))).toEqual(lines.map(escapeHtml));
  });
});

describe('highlightLines', () => {
  it('picks a grammar from the file name and escapes markup', async () => {
    const hl = await highlightLines(['x = "<b>"'], 'a/b.py', null);
    expect(hl.grammar).toBe('py');
    expect(hl.lines[0]).not.toContain('<b>');
    expect(hl.lines[0]).toContain('&lt;b&gt;');
  });

  it('falls back to escaped plain text when no grammar fits', async () => {
    const hl = await highlightLines(['<script>alert(1)</script>'], 'notes.unknownext', null);
    expect(hl.grammar).toBeNull();
    expect(hl.lines).toEqual(['&lt;script&gt;alert(1)&lt;/script&gt;']);
  });

  it('orders grammar candidates: extension, base name, reported language', () => {
    expect(grammarCandidates('src/Dockerfile', null)).toEqual(['dockerfile']);
    expect(grammarCandidates('x/y.PY', 'python')).toEqual(['py', 'y.py', 'python']);
  });
});

describe('innermostAt (click a line → select its function)', () => {
  it('selects the method that contains the line', () => {
    expect(innermostAt(g, MODELS, 15)).toBe('python:app/models.py::Circle.area');
    expect(innermostAt(g, MODELS, 17)).toBe('python:app/models.py::Circle.describe');
  });

  it('a decorator line belongs to its function', () => {
    expect(innermostAt(g, MODELS, 10)).toBe('python:app/models.py::Circle.square');
  });

  it('a class line outside any method selects the class', () => {
    expect(innermostAt(g, MODELS, 6)).toBe('python:app/models.py::Circle');
    expect(innermostAt(g, MODELS, 9)).toBe('python:app/models.py::Circle');
  });

  it('a module-level line selects nothing', () => {
    expect(innermostAt(g, MODELS, 3)).toBeNull();
  });
});

describe('nodeLines', () => {
  it('gives function ranges and nothing for files', () => {
    expect(nodeLines(g.node('python:app/models.py::Circle.area'))).toEqual([14, 15]);
    expect(nodeLines(g.node(MODELS))).toBeNull();
  });
});

describe('callSiteMarks', () => {
  it('marks call sites from the graph and flags inferred ones', () => {
    const marks = callSiteMarks(g, 'app/main.py');
    // line 12: slugify (static) + Circle.describe (inferred) → inferred wins
    expect(marks.get(12)?.provenance).toBe('inferred');
    expect(marks.get(12)?.title).toMatch(/Circle\.describe · inferred/);
    expect(marks.get(12)?.title).toMatch(/slugify · static/);
    expect(marks.get(11)?.provenance).toBe('static');
    expect(marks.get(30)?.title).toMatch(/builtins\.print \(external\)/);
    // only lines with a recorded call are marked
    const sites = new Set(g.doc.edges.filter((e) => e.kind === 'calls' && e.site?.file === 'app/main.py').map((e) => e.site!.line));
    expect(new Set(marks.keys())).toEqual(sites);
    expect(g.node(MAIN)).toBeDefined();
  });
});

describe('buildTree', () => {
  const f = (path: string, in_graph = true): FileEntry => ({ path, size: 1, in_graph, node_id: in_graph ? `python:${path}` : null, language: in_graph ? 'python' : null });
  it('nests directories, sorts names and counts graph files', () => {
    const t = buildTree([f('b/z.py'), f('README.md', false), f('a/x/y.py'), f('a/w.py'), f('b/c.txt', false)]);
    expect(t.dirs.map((d) => d.path)).toEqual(['a/', 'b/']);
    expect(t.files.map((x) => x.path)).toEqual(['README.md']);
    expect(t.dirs[0].dirs[0].path).toBe('a/x/');
    expect(t.dirs[0].files.map((x) => x.path)).toEqual(['a/w.py']);
    expect(graphFileCount(t)).toBe(3);
    expect(graphFileCount(t.dirs[1])).toBe(1);
  });
});
