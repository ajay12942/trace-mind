import { sha1Hex } from './sha1';
import type { GEdge, GNode, GraphDoc, UnderlyingEdge } from './types';

/** Same formula as codemind-server's edge_id(). */
export function edgeId(e: GEdge): string {
  const site = e.site ? `${e.site.file}:${e.site.line}` : '';
  return 'e:' + sha1Hex(`${e.from}|${e.to}|${e.kind}|${site}`).slice(0, 12);
}

/** Read-only index over a graph document. */
export class GraphIndex {
  readonly doc: GraphDoc;
  readonly nodes = new Map<string, GNode>();
  readonly edgeIds: string[];
  readonly parent = new Map<string, string>();
  readonly children = new Map<string, string[]>();
  readonly outEdges = new Map<string, number[]>();
  readonly inEdges = new Map<string, number[]>();
  /** Edges whose endpoints both exist (all of them, for a validated graph). */
  readonly liveEdges: number[] = [];
  readonly files: GNode[];
  private fileCache = new Map<string, string | null>();

  constructor(doc: GraphDoc) {
    this.doc = doc;
    for (const n of doc.nodes) this.nodes.set(n.id, n);
    this.edgeIds = doc.edges.map(edgeId);
    doc.edges.forEach((e, i) => {
      if (!this.nodes.has(e.from) || !this.nodes.has(e.to)) return;
      this.liveEdges.push(i);
      push(this.outEdges, e.from, i);
      push(this.inEdges, e.to, i);
      if (e.kind === 'contains' && e.from !== e.to && !this.parent.has(e.to)) {
        this.parent.set(e.to, e.from);
        push(this.children, e.from, e.to);
      }
    });
    this.files = doc.nodes
      .filter((n) => n.kind === 'file')
      .sort((a, b) => (a.file ?? '').localeCompare(b.file ?? ''));
  }

  node(id: string): GNode | undefined {
    return this.nodes.get(id);
  }

  childrenOf(id: string): GNode[] {
    return (this.children.get(id) ?? []).map((c) => this.nodes.get(c)!).filter(Boolean);
  }

  /** The file node containing `id` (itself for a file), or null for externals. */
  fileOf(id: string): string | null {
    if (this.fileCache.has(id)) return this.fileCache.get(id)!;
    let cur: string | undefined = id;
    let found: string | null = null;
    while (cur) {
      if (this.nodes.get(cur)?.kind === 'file') {
        found = cur;
        break;
      }
      cur = this.parent.get(cur);
    }
    this.fileCache.set(id, found);
    return found;
  }

  /** Ancestors from parent up to (and including) the root container. */
  ancestors(id: string): string[] {
    const out: string[] = [];
    let cur = this.parent.get(id);
    while (cur) {
      out.push(cur);
      cur = this.parent.get(cur);
    }
    return out;
  }

  underlying(i: number): UnderlyingEdge {
    const e = this.doc.edges[i];
    const u: UnderlyingEdge = {
      edge_id: this.edgeIds[i],
      from: e.from,
      to: e.to,
      kind: e.kind,
      provenance: e.provenance,
      site: e.site,
    };
    if (typeof e.metadata?.reason === 'string') u.reason = e.metadata.reason;
    if (typeof e.metadata?.callee === 'string') u.callee = e.metadata.callee;
    return u;
  }

  /** Entry-point descendants (including the file itself). */
  hasEntryPoint(fileId: string): boolean {
    const stack = [fileId];
    while (stack.length) {
      const id = stack.pop()!;
      if (this.nodes.get(id)?.entry_point) return true;
      stack.push(...(this.children.get(id) ?? []));
    }
    return false;
  }
}

function push<K, V>(m: Map<K, V[]>, k: K, v: V) {
  const arr = m.get(k);
  if (arr) arr.push(v);
  else m.set(k, [v]);
}
