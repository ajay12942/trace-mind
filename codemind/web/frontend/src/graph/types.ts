// Mirrors codemind/schemas/graph.schema.json (v0.1) and the workspace API.
// Nothing here is language-specific: the UI works from the graph alone.

export type Provenance = 'static' | 'inferred' | 'observed';
export const PROVENANCES: Provenance[] = ['static', 'inferred', 'observed'];

export interface Range {
  start: [number, number];
  end: [number, number];
}

export interface GNode {
  id: string;
  kind: string;
  language: string;
  name: string;
  file: string | null;
  range: Range | null;
  signature: string | null;
  entry_point: boolean;
  metadata?: Record<string, unknown>;
}

export interface Site {
  file: string;
  line: number;
}

export interface GEdge {
  from: string;
  to: string;
  kind: string;
  provenance: Provenance;
  site: Site | null;
  metadata?: Record<string, unknown>;
}

export interface GraphDoc {
  schema_version: string;
  project: { root: string; languages: string[] };
  nodes: GNode[];
  edges: GEdge[];
}

export interface UnderlyingEdge {
  edge_id: string;
  from: string;
  to: string;
  kind: string;
  provenance: Provenance;
  site: Site | null;
  reason?: string;
  callee?: string;
}

export type EdgeStyle = 'static' | 'mixed' | 'inferred';

export interface AggregatedEdge {
  id: string;
  from: string;
  to: string;
  kind: string;
  count: number;
  provenance: Record<Provenance, number>;
  style: EdgeStyle;
  underlying: UnderlyingEdge[];
}

export interface FileEdgesResponse {
  edges: AggregatedEdge[];
  totals: {
    aggregated_edges: number;
    underlying_edges: number;
    dropped: Record<string, number>;
  };
}

/** Reserved for the runtime overlay (Phase 3+). Never set in Phase 2. */
export type RuntimeStatus = 'executed' | 'breakpoint_hit' | 'not_reached';
