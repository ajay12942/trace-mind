// Pure helpers for the Source Explorer. Nothing here knows any programming
// language: line ranges come from the graph, highlighting is presentation only.

import type { FileEntry } from '../api';
import type { GNode, Provenance } from '../graph/types';
import { shortName } from '../map/actions';
import type { GraphIndex } from '../graph/model';

/**
 * Split highlighter HTML into one balanced HTML string per source line.
 * Spans that cross a newline (multi-line strings, docstrings, comments) are
 * closed at the end of the line and reopened at the start of the next, so each
 * line can be rendered (and highlighted) on its own.
 */
export function splitHighlighted(html: string): string[] {
  const lines: string[] = [];
  const open: string[] = []; // opening tags currently in effect
  let cur = '';
  const re = /(<span[^>]*>)|(<\/span>)|(\n)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(html))) {
    cur += html.slice(last, m.index);
    last = re.lastIndex;
    if (m[1]) {
      open.push(m[1]);
      cur += m[1];
    } else if (m[2]) {
      open.pop();
      cur += m[2];
    } else {
      lines.push(cur + '</span>'.repeat(open.length));
      cur = open.join('');
    }
  }
  cur += html.slice(last);
  lines.push(cur + '</span>'.repeat(open.length));
  return lines;
}

/** Escape text for use as HTML (the fallback when no highlighter applies). */
export function escapeHtml(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

/**
 * The source lines of `text`, numbered like the server (Rust `str::lines`) and
 * the parser: split on "\n" only, a trailing "\r" dropped, no final empty line.
 */
export function splitLines(text: string): string[] {
  if (text === '') return [];
  const lines = text.split('\n').map((l) => (l.endsWith('\r') ? l.slice(0, -1) : l));
  if (lines[lines.length - 1] === '') lines.pop();
  return lines;
}

const RANGED = new Set(['function', 'class']);

function contains(n: GNode, line: number): boolean {
  return !!n.range && n.range.start[0] <= line && line <= n.range.end[0];
}

/**
 * The innermost function containing `line` of `fileId`; failing that the
 * innermost class; failing that null. Uses only `contains` edges and ranges.
 */
export function innermostAt(g: GraphIndex, fileId: string, line: number): string | null {
  let bestFn: GNode | null = null;
  let bestCls: GNode | null = null;
  const depth = (n: GNode) => g.ancestors(n.id).length;
  const stack = [...(g.children.get(fileId) ?? [])];
  while (stack.length) {
    const id = stack.pop()!;
    const n = g.node(id);
    if (!n || !RANGED.has(n.kind) || !contains(n, line)) continue;
    if (n.kind === 'function' && (!bestFn || depth(n) > depth(bestFn))) bestFn = n;
    if (n.kind === 'class' && (!bestCls || depth(n) > depth(bestCls))) bestCls = n;
    stack.push(...(g.children.get(id) ?? []));
  }
  return (bestFn ?? bestCls)?.id ?? null;
}

/** Line numbers (inclusive) a node covers, or null for nodes without a range. */
export function nodeLines(n: GNode | undefined): [number, number] | null {
  if (!n?.range || n.kind === 'file') return null;
  return [n.range.start[0], n.range.end[0]];
}

export interface TreeDir {
  name: string;
  path: string; // "" for the root, "a/b/" for directories
  dirs: TreeDir[];
  files: FileEntry[];
}

/** Build a directory tree from the flat /api/files list, sorted by name. */
export function buildTree(files: FileEntry[]): TreeDir {
  const root: TreeDir = { name: '', path: '', dirs: [], files: [] };
  for (const f of files) {
    const parts = f.path.split('/');
    let dir = root;
    for (let i = 0; i < parts.length - 1; i++) {
      const path = parts.slice(0, i + 1).join('/') + '/';
      let next = dir.dirs.find((d) => d.path === path);
      if (!next) {
        next = { name: parts[i], path, dirs: [], files: [] };
        dir.dirs.push(next);
      }
      dir = next;
    }
    dir.files.push(f);
  }
  const sort = (d: TreeDir) => {
    d.dirs.sort((a, b) => a.name.localeCompare(b.name));
    d.files.sort((a, b) => a.path.localeCompare(b.path));
    d.dirs.forEach(sort);
  };
  sort(root);
  return root;
}

/** Number of files under a directory that are part of the graph. */
export function graphFileCount(d: TreeDir): number {
  return d.files.filter((f) => f.in_graph).length + d.dirs.reduce((s, c) => s + graphFileCount(c), 0);
}

export interface GutterMark {
  provenance: Provenance; // the weakest provenance on this line (inferred wins)
  title: string;
}

/** Gutter markers for every recorded call site in `path` (from the graph only). */
export function callSiteMarks(g: GraphIndex, path: string): Map<number, GutterMark> {
  const byLine = new Map<number, { inferred: boolean; observed: boolean; lines: string[] }>();
  for (const i of g.liveEdges) {
    const e = g.doc.edges[i];
    if (e.kind !== 'calls' || e.site?.file !== path) continue;
    const u = g.underlying(i);
    const slot = byLine.get(e.site.line) ?? { inferred: false, observed: false, lines: [] };
    if (e.provenance === 'inferred') slot.inferred = true;
    if (e.provenance === 'observed') slot.observed = true;
    const target = g.node(e.to)?.kind === 'external' ? `${g.node(e.to)!.name} (external)` : shortName(e.to);
    slot.lines.push(`calls ${target} · ${e.provenance}${u.reason ? ` (${u.reason.replace(/_/g, ' ')})` : ''}`);
    byLine.set(e.site.line, slot);
  }
  const out = new Map<number, GutterMark>();
  for (const [line, s] of byLine) {
    out.set(line, { provenance: s.inferred ? 'inferred' : s.observed ? 'observed' : 'static', title: s.lines.join('\n') });
  }
  return out;
}
