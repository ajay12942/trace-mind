// Automatic layout with elkjs (layered, left-to-right, nested groups).

import type { ELK, ElkExtendedEdge, ElkNode } from 'elkjs/lib/elk-api';

import { SIZES, type MapEdge, type MapNode } from './flow';

let elkPromise: Promise<ELK> | null = null;

/**
 * In the browser ELK runs in a Web Worker so a large layout never blocks the
 * page (pan, zoom and search stay responsive). Tests run in Node: in-process.
 */
function getElk(): Promise<ELK> {
  elkPromise ??= (async () => {
    if (typeof Worker !== 'undefined') {
      const [{ default: ElkApi }, { default: workerUrl }] = await Promise.all([
        import('elkjs/lib/elk-api.js'),
        import('elkjs/lib/elk-worker.min.js?url'),
      ]);
      return new ElkApi({ workerFactory: () => new Worker(workerUrl) });
    }
    const { default: Bundled } = await import('elkjs/lib/elk.bundled.js');
    return new Bundled();
  })();
  return elkPromise;
}

/** Above this many nodes, trade a little crossing quality for speed. */
const LARGE_GRAPH = 150;
const FAST_OPTIONS: Record<string, string> = {
  'elk.layered.thoroughness': '1',
  'elk.layered.crossingMinimization.greedySwitch.type': 'OFF',
};

const ROOT_OPTIONS: Record<string, string> = {
  'elk.algorithm': 'layered',
  'elk.direction': 'RIGHT',
  'elk.hierarchyHandling': 'INCLUDE_CHILDREN',
  'elk.layered.spacing.nodeNodeBetweenLayers': '130',
  'elk.spacing.nodeNode': '26',
  'elk.spacing.edgeNode': '18',
  'elk.layered.nodePlacement.strategy': 'BRANDES_KOEPF',
  'elk.separateConnectedComponents': 'true',
  'elk.spacing.componentComponent': '48',
  'elk.aspectRatio': '1.7',
};

const pad = SIZES.groupPadding;
const GROUP_OPTIONS = { 'elk.padding': `[top=${pad.top},left=${pad.left},bottom=${pad.bottom},right=${pad.right}]` };

export interface Placement {
  x: number;
  y: number;
  width: number;
  height: number;
}

export async function computeLayout(nodes: MapNode[], edges: MapEdge[]): Promise<Map<string, Placement>> {
  const byParent = new Map<string | undefined, MapNode[]>();
  const parentOf = new Map<string, string | undefined>();
  for (const n of nodes) {
    parentOf.set(n.id, n.parentId);
    const list = byParent.get(n.parentId) ?? [];
    list.push(n);
    byParent.set(n.parentId, list);
  }
  const build = (n: MapNode): ElkNode => {
    const kids = byParent.get(n.id);
    if (kids?.length) return { id: n.id, layoutOptions: GROUP_OPTIONS, children: kids.map(build) };
    const size = n.type === 'file' || n.type === 'fileGroup' ? SIZES.file : SIZES.symbol;
    return { id: n.id, width: size.width, height: size.height };
  };
  const isAncestor = (a: string, b: string) => {
    for (let p = parentOf.get(b); p; p = parentOf.get(p)) if (p === a) return true;
    return false;
  };
  const elkEdges: ElkExtendedEdge[] = edges
    .filter((e) => !isAncestor(e.source, e.target) && !isAncestor(e.target, e.source))
    .map((e) => ({ id: e.id, sources: [e.source], targets: [e.target] }));

  const root: ElkNode = {
    id: '__root__',
    layoutOptions: nodes.length > LARGE_GRAPH ? { ...ROOT_OPTIONS, ...FAST_OPTIONS } : ROOT_OPTIONS,
    children: (byParent.get(undefined) ?? []).map(build),
    edges: elkEdges,
  };
  const out = await (await getElk()).layout(root);
  const placements = new Map<string, Placement>();
  const walk = (n: ElkNode) => {
    for (const c of n.children ?? []) {
      placements.set(c.id, { x: c.x ?? 0, y: c.y ?? 0, width: c.width ?? 0, height: c.height ?? 0 });
      walk(c);
    }
  };
  walk(out);
  return placements;
}

/** Apply placements: child positions are relative to their parent (as in ELK). */
export function applyLayout(nodes: MapNode[], placements: Map<string, Placement>): MapNode[] {
  return nodes.map((n) => {
    const p = placements.get(n.id);
    if (!p) return n;
    const sized = n.type === 'fileGroup' || n.type === 'classGroup';
    return {
      ...n,
      position: { x: p.x, y: p.y },
      ...(sized ? { width: p.width, height: p.height, style: { width: p.width, height: p.height } } : {}),
    };
  });
}
