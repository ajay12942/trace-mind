import { useCallback, useEffect, useMemo, useState } from 'react';
import { ReactFlowProvider } from '@xyflow/react';

import { api, type Health } from './api';
import { toFlow, type MapEdge, type MapNode } from './graph/flow';
import { applyLayout, computeLayout } from './graph/layout';
import { GraphIndex } from './graph/model';
import { collapseFile, emptyView, project, type Filters, type ViewState } from './graph/projection';
import { ActionsContext, type MapActions, type Selection } from './map/actions';
import { MapView } from './map/MapView';
import { EdgeDetails, NodeInspector, PathInspector } from './ui/Details';
import { FileTree } from './ui/FileTree';
import { StatusBar } from './ui/StatusBar';
import { TopBar } from './ui/TopBar';

export interface Laid {
  nodes: MapNode[];
  edges: MapEdge[];
  key: number;
}

export default function App() {
  const [g, setG] = useState<GraphIndex | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [view, setView] = useState<ViewState>(emptyView);
  const [selection, setSelection] = useState<Selection>(null);
  const [centerReq, setCenterReq] = useState<{ id: string; nonce: number } | null>(null);
  const [laid, setLaid] = useState<Laid | null>(null);
  const [layouting, setLayouting] = useState(true);
  const [treeOpen, setTreeOpen] = useState(true);

  useEffect(() => {
    Promise.all([api.graph(), api.health()])
      .then(([doc, h]) => {
        setG(new GraphIndex(doc));
        setHealth(h);
      })
      .catch((e) => setLoadError(String(e?.message ?? e)));
  }, []);

  const proj = useMemo(() => (g ? project(g, view) : null), [g, view]);
  const flow = useMemo(() => (g && proj ? toFlow(g, proj, view) : null), [g, proj, view]);

  useEffect(() => {
    if (!flow) return;
    let cancelled = false;
    setLayouting(true);
    computeLayout(flow.nodes, flow.edges)
      .then((placements) => {
        if (cancelled) return;
        setLaid((prev) => ({ nodes: applyLayout(flow.nodes, placements), edges: flow.edges, key: (prev?.key ?? 0) + 1 }));
        setLayouting(false);
      })
      .catch((e) => {
        if (!cancelled) setLoadError(`layout failed: ${e?.message ?? e}`);
      });
    return () => {
      cancelled = true;
    };
  }, [flow]);

  /** The map node that stands for `id` right now (itself, or its nearest visible container). */
  const mapNodeFor = useCallback(
    (id: string | null): string | null => {
      if (!id || !g || !proj) return null;
      if (proj.visible.has(id)) return id;
      for (const a of g.ancestors(id)) if (proj.visible.has(a)) return a;
      return null;
    },
    [g, proj],
  );

  const actions: MapActions = useMemo(
    () => ({
      toggleFile(fileId) {
        if (!g) return;
        setView((v) => {
          if (v.expandedFiles.has(fileId)) return collapseFile(g, v, fileId);
          return { ...v, expandedFiles: new Set(v.expandedFiles).add(fileId) };
        });
      },
      toggleFocus(nodeId) {
        setView((v) => {
          const focused = new Set(v.focused);
          if (focused.has(nodeId)) focused.delete(nodeId);
          else focused.add(nodeId);
          return { ...v, focused };
        });
        setSelection({ kind: 'node', id: nodeId, nonce: Date.now() });
      },
      selectNode(nodeId, opts) {
        if (!g) return;
        const n = g.node(nodeId);
        if (!n || n.kind === 'external') return;
        const file = g.fileOf(nodeId);
        if (n.kind !== 'file' && file) {
          setView((v) => (v.expandedFiles.has(file) ? v : { ...v, expandedFiles: new Set(v.expandedFiles).add(file) }));
        }
        setSelection({ kind: 'node', id: nodeId, line: opts?.line, scroll: opts?.scroll, nonce: Date.now() });
        if (opts?.center) setCenterReq({ id: nodeId, nonce: Date.now() });
      },
      selectEdge(edgeId) {
        setSelection({ kind: 'edge', id: edgeId });
      },
      openPath(path) {
        setSelection({ kind: 'path', path });
      },
    }),
    [g],
  );

  const setFilters = useCallback((filters: Filters) => setView((v) => ({ ...v, filters })), []);

  const selectedMapNode = selection?.kind === 'node' ? mapNodeFor(selection.id) : null;
  const centerOn = useMemo(() => {
    if (!centerReq) return null;
    const id = mapNodeFor(centerReq.id);
    return id ? { id, nonce: centerReq.nonce } : null;
  }, [centerReq, mapNodeFor]);

  const displayed = useMemo(() => {
    if (!laid) return null;
    const selEdge = selection?.kind === 'edge' ? selection.id : null;
    const nodes = laid.nodes.map((n) => (n.id === selectedMapNode ? { ...n, selected: true } : n.selected ? { ...n, selected: false } : n));
    const edges = laid.edges.map((e) => {
      const related = selectedMapNode !== null && (e.source === selectedMapNode || e.target === selectedMapNode);
      const extra = e.id === selEdge ? ' is-selected' : related ? ' is-related' : selectedMapNode ? ' is-dimmed' : '';
      return extra ? { ...e, className: `${e.className}${extra}`, selected: e.id === selEdge } : e;
    });
    return { nodes, edges };
  }, [laid, selection, selectedMapNode]);

  if (loadError) return <div className="cm-fatal">CodeMind could not load the workspace: {loadError}</div>;
  if (!g || !health || !proj) return <div className="cm-fatal cm-muted">Loading graph…</div>;

  const selectedEdge = selection?.kind === 'edge' ? proj.edges.find((e) => e.id === selection.id) : undefined;
  const projectName = g.doc.project.root.split('/').filter(Boolean).pop() ?? g.doc.project.root;
  const activePath =
    selection?.kind === 'node' ? g.node(selection.id)?.file ?? null : selection?.kind === 'path' ? selection.path : null;

  return (
    <ActionsContext.Provider value={actions}>
      <ReactFlowProvider>
        <div className="cm-app" data-layout={layouting ? 'busy' : 'ready'}>
          <TopBar g={g} filters={view.filters} onFilters={setFilters} projectName={projectName} />
          <main className={`cm-main${treeOpen ? ' has-tree' : ''}`}>
            {treeOpen ? (
              <FileTree activePath={activePath} onClose={() => setTreeOpen(false)} />
            ) : (
              <button className="cm-tree-open" onClick={() => setTreeOpen(true)} title="Show the file tree" aria-label="Show the file tree">
                »
              </button>
            )}
            <div className="cm-map" data-testid="map">
              {displayed && (
                <MapView
                  nodes={displayed.nodes}
                  edges={displayed.edges}
                  layoutKey={laid?.key ?? 0}
                  centerOn={centerOn}
                  onPaneClick={() => setSelection(null)}
                />
              )}
              {layouting && <div className="cm-busy">laying out…</div>}
            </div>
            <aside className="cm-side" data-testid="side-panel">
              {selection?.kind === 'node' && <NodeInspector g={g} sel={selection} />}
              {selection?.kind === 'path' && <PathInspector path={selection.path} />}
              {selection?.kind === 'edge' &&
                (selectedEdge ? (
                  <EdgeDetails g={g} agg={selectedEdge} onOpenSite={(site, nodeId) => actions.selectNode(nodeId, { center: true, line: site.line })} />
                ) : (
                  <div className="cm-muted cm-pad">This edge is no longer on the map.</div>
                ))}
              {!selection && (
                <div className="cm-pad cm-muted cm-hint">
                  <p><b>Select</b> a file or function to open its source, callers and callees, or an edge to list its call sites.</p>
                  <p>In the source, <b>click a line</b> to select the function that contains it.</p>
                  <p><b>+</b> expands a file · <b>⇄</b> shows a function's direct callers and callees · double-click does the same.</p>
                </div>
              )}
            </aside>
          </main>
          <StatusBar health={health} proj={proj} layouting={layouting} />
        </div>
      </ReactFlowProvider>
    </ActionsContext.Provider>
  );
}
