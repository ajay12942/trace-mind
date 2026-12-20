import { createContext, useContext } from 'react';

/**
 * What the side panel shows.
 * - node: a graph node; `line` marks a line to bring into view (a call site or
 *   a clicked line), `nonce` re-triggers scrolling when the same target repeats.
 * - edge: an aggregated map edge.
 * - path: a project file that is not a graph node (opened from the file tree).
 */
export type Selection =
  | { kind: 'node'; id: string; line?: number; nonce: number; scroll?: 'range' | 'nearest' }
  | { kind: 'edge'; id: string }
  | { kind: 'path'; path: string }
  | { kind: 'agentcall'; session: string; seq: number }
  | null;

export interface SelectOptions {
  /** Centre the map on the node. */
  center?: boolean;
  /** A source line to mark and scroll to (e.g. a call site). */
  line?: number;
  /** 'nearest' keeps the source view still if the line is already visible. */
  scroll?: 'range' | 'nearest';
}

export interface MapActions {
  toggleFile(fileId: string): void;
  toggleFocus(nodeId: string): void;
  selectNode(nodeId: string, opts?: SelectOptions): void;
  selectEdge(edgeId: string): void;
  openPath(path: string): void;
}

export const ActionsContext = createContext<MapActions | null>(null);

export function useActions(): MapActions {
  const a = useContext(ActionsContext);
  if (!a) throw new Error('ActionsContext missing');
  return a;
}

/** Short display name for a node id: the qualified name, or the file path. */
export function shortName(id: string): string {
  const i = id.indexOf('::');
  if (i >= 0) return id.slice(i + 2);
  const c = id.indexOf(':');
  return c >= 0 ? id.slice(c + 1) : id;
}
