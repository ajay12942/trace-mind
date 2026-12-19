import type { FileEdgesResponse, GraphDoc, Provenance, Site, GNode } from './graph/types';

export interface Health {
  status: string;
  schema_version: string;
  project: { root: string; languages: string[] };
  counts: {
    files: number;
    functions: number;
    classes: number;
    externals: number;
    edges: Record<Provenance, number>;
    edges_by_kind: Record<string, number>;
    edges_total: number;
  };
}

export interface RelatedEntry {
  edge_id: string;
  from: string;
  to: string;
  kind: string;
  provenance: Provenance;
  site: Site | null;
  reason?: string;
  callee?: string;
  node: Pick<GNode, 'id' | 'kind' | 'language' | 'name' | 'file' | 'range' | 'signature' | 'entry_point'>;
}

export interface NodeDetails {
  node: GNode;
  parent: string | null;
  children: RelatedEntry['node'][];
  callers: RelatedEntry[];
  callees: RelatedEntry[];
  imports: RelatedEntry[];
  imported_by: RelatedEntry[];
}

export interface SourceText {
  path: string;
  language: string | null;
  total_lines: number;
  start: number;
  end: number;
  text: string;
}

export interface FileEntry {
  path: string;
  size: number;
  in_graph: boolean;
  node_id: string | null;
  language: string | null;
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

async function get<T>(path: string): Promise<T> {
  const resp = await fetch(path, { headers: { Accept: 'application/json' } });
  const body = await resp.json().catch(() => null);
  if (!resp.ok) {
    const err = body?.error ?? {};
    throw new ApiError(resp.status, err.code ?? 'error', err.message ?? `${resp.status} ${resp.statusText}`);
  }
  return body as T;
}

const enc = encodeURIComponent;

export const api = {
  health: () => get<Health>('/api/health'),
  graph: () => get<GraphDoc>('/api/graph'),
  fileEdges: () => get<FileEdgesResponse>('/api/file-edges'),
  node: (id: string) => get<NodeDetails>(`/api/node/${enc(id)}`),
  source: (path: string, start?: number, end?: number) =>
    get<SourceText>(
      `/api/source?path=${enc(path)}` + (start ? `&start=${start}` : '') + (end ? `&end=${end}` : ''),
    ),
  files: () => get<{ files: FileEntry[]; truncated: boolean }>('/api/files'),
};
