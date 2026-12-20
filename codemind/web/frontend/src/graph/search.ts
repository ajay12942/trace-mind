import type { GraphIndex } from './model';
import type { GNode } from './types';

const SEARCHABLE = new Set(['file', 'function', 'class']);

export interface SearchHit {
  node: GNode;
  score: number;
}

/** Find files, classes and functions by name (or path for files). */
export function search(g: GraphIndex, query: string, limit = 20): SearchHit[] {
  const q = query.trim().toLowerCase();
  if (!q) return [];
  const hits: SearchHit[] = [];
  for (const n of g.doc.nodes) {
    if (!SEARCHABLE.has(n.kind)) continue;
    const name = n.name.toLowerCase();
    const path = (n.file ?? '').toLowerCase();
    let score = 0;
    if (name === q) score = 100;
    else if (name.startsWith(q)) score = 80;
    else if (name.includes(q)) score = 60;
    else if (n.kind === 'file' && path.includes(q)) score = 40;
    if (!score) continue;
    if (n.kind === 'function') score += 3;
    if (n.kind === 'class') score += 2;
    hits.push({ node: n, score });
  }
  hits.sort((a, b) => b.score - a.score || a.node.name.length - b.node.name.length || cmp(a.node.id, b.node.id));
  return hits.slice(0, limit);
}

function cmp(a: string, b: string) {
  return a < b ? -1 : a > b ? 1 : 0;
}
