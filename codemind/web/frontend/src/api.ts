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
  /** Phase 3: whether the context-engine worker is running (error mapping, slices). */
  context_engine?: boolean;
  /** Phase 4: bumped whenever the graph is replaced by a refresh. */
  graph_version?: number;
  /** Phase 4: whether agent connections are enabled (started by `codemind start`). */
  agent_routes?: boolean;
}

// ------------------------------------------------------------------ agent sessions (Phase 4)

export interface GraphInfo {
  graph_revision: string;
  analysed_at: string;
  languages: string[];
}

export interface SessionSummary {
  id: string;
  status: 'active' | 'ended';
  created_at: string;
  ended_at: string | null;
  ended_reason: string | null;
  client: { name?: string; version?: string; title?: string };
  calls: number;
  chars: number;
  est_tokens: number;
  log_path: string | null;
}

export interface Measure {
  chars: number;
  est_tokens: number;
  sections: Record<'source' | 'relationships' | 'metadata', { chars: number; est_tokens: number }>;
}

export interface CallEntry {
  seq: number;
  time: string;
  duration_ms: number;
  tool: string;
  input: Record<string, unknown>;
  status: 'ok' | 'error';
  error_code: string | null;
  summary: string;
  sizes: Measure;
  returned: { full?: string[]; relevant?: string[]; files?: string[]; edges?: number };
  whole_files_new: string[];
}

export interface UsageRecord {
  seq: number;
  imported_at: string;
  source: string;
  source_name?: string;
  agent?: string | null;
  agent_version?: string | null;
  model?: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  cache_write_tokens: number | null;
  [key: string]: unknown;
}

export interface Figures {
  estimator: string;
  estimator_label: string;
  codemind_retrieval: {
    label: string;
    chars: number;
    est_tokens: number;
    calls: number;
    by_tool: Record<string, { calls: number; chars: number; errors: number; est_tokens: number }>;
    by_section: Record<string, { chars: number; est_tokens: number }>;
  };
  whole_file_reference: { label: string; files: number; chars: number; est_tokens: number; paths: string[] };
  agent_reported: { label: string; available: boolean; imports: UsageRecord[] };
}

export interface SessionDetail extends SessionSummary {
  history: CallEntry[];
  figures: Figures;
  inspected: { node: string; seq: number }[];
  relevant: { node: string; seq: number }[];
  files: { path: string; seq: number }[];
  relationships: (CtxEdge & { seq: number })[];
  graph: GraphInfo;
  stale_files: { path: string; reason: string }[];
}

export interface RefreshReport {
  graph_revision_before: string;
  graph_revision_after: string;
  changed: boolean;
  duration_ms: number;
  files: { analysed: number; added: string[]; removed: string[]; modified: string[] };
  graph_change: {
    nodes: { added: string[]; removed: string[]; changed: string[] };
    edges: { added: { total: number }; removed: { total: number }; truncated: boolean };
  };
  stale_files_after: { path: string; reason: string }[];
  statement: string;
  graph_version?: number;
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

async function post<T>(path: string, body: unknown): Promise<T> {
  const resp = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(body),
  });
  const data = await resp.json().catch(() => null);
  if (!resp.ok) {
    const err = data?.error ?? {};
    throw new ApiError(resp.status, err.code ?? 'error', err.message ?? `${resp.status} ${resp.statusText}`);
  }
  return data as T;
}

// ------------------------------------------------------------------ context engine (Phase 3)

export type Certainty = 'direct' | 'symbol' | 'candidate' | 'selected';

export interface Ref {
  file: string;
  start: number;
  end: number;
}

export interface CtxEdge {
  from: string;
  to: string;
  kind: string;
  provenance: Provenance;
  site: Site | null;
  metadata?: Record<string, unknown>;
}

export interface Frame {
  index: number;
  chain: number;
  raw: string;
  file: string | null;
  line: number | null;
  function: string | null;
  code: string | null;
  scope: string;
  status: 'mapped' | 'external' | 'unmatched';
  resolved_file: string | null;
  resolved_by: string | null;
  external_reason: string | null;
  matches: string[];
  certainty: Certainty | null;
  warnings: string[];
}

export interface Match {
  node: string;
  kind: string;
  name: string;
  certainty: Certainty;
  score: number | null;
  ref: Ref | null;
  evidence: Record<string, unknown>[];
  warnings: string[];
}

export interface Mapping {
  engine_version: string;
  input: { mode: 'traceback' | 'symbol' | 'message' | 'node'; language: string | null };
  exception: { type: string | null; message: string | null; chained: { type: string | null; message: string | null }[] } | null;
  frames: Frame[];
  matches: Match[];
  unmatched: Record<string, unknown>[];
  call_path: {
    steps: { from: string; to: string; frames: number[]; edge: CtxEdge }[];
    gaps: { from: string; to: string; frames: number[]; reason: string }[];
  };
}

export interface SliceItem {
  key: string;
  kind: 'error_location' | 'function' | 'module' | 'constant' | 'import' | string;
  node: string | null;
  reason: string[];
  certainty: Certainty | null;
  ref: Ref;
  via: CtxEdge | null;
  depth: number;
  lines: number;
  signature?: string;
  text?: string;
  highlight_line?: number;
}

export interface Slice {
  engine_version: string;
  focus: string[];
  params: { depth: number; max_functions: number; max_lines: number };
  items: SliceItem[];
  relationships: CtxEdge[];
  external_dependencies: string[];
  cut: { key: string; kind: string; node: string | null; reason: string[]; ref: Ref; lines: number; limit: string }[];
  totals: { items: number; functions: number; lines: number; cut: number };
}

const enc = encodeURIComponent;

export const api = {
  mapError: (body: { text?: string; node?: string }) => post<Mapping>('/api/error', body),
  slice: (body: { mapping?: Mapping; text?: string; node?: string; session?: string; depth?: number }) =>
    post<Slice>('/api/slice', body),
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

/** Inspector routes: need the sign-in cookie set by the one-time link `codemind start` prints. */
export const agentApi = {
  whoami: () => get<{ authenticated: boolean; agent_routes: boolean }>('/api/ui/whoami'),
  sessions: () => get<{ sessions: SessionSummary[]; active: string | null; graph: GraphInfo }>('/api/ui/agent/sessions'),
  session: (id: string) => get<SessionDetail>(`/api/ui/agent/sessions/${enc(id)}`),
  result: (id: string, seq: number) =>
    get<{ session: string; seq: number; text: string }>(`/api/ui/agent/sessions/${enc(id)}/calls/${seq}`),
  end: (id: string) => post<{ ended: string }>(`/api/ui/agent/sessions/${enc(id)}/end`, {}),
  usage: (id: string, text: string, name: string) =>
    post<{ usage: UsageRecord }>(`/api/ui/agent/sessions/${enc(id)}/usage`, { text, name }),
  refresh: () => post<RefreshReport>('/api/ui/refresh', {}),
};
