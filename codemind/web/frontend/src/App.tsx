import { useCallback, useEffect, useMemo, useState } from 'react';
import { ReactFlowProvider } from '@xyflow/react';

import { api, type Health, type Mapping, type RefreshReport, type SessionDetail, type Slice } from './api';
import { AgentPanel } from './agent/AgentPanel';
import { CallInspector } from './agent/CallInspector';
import { agentFilesToExpand, agentMarks, agentNodes, callNodes } from './agent/overlay';
import { callPathKeys, carries, edgeKeys, filesToExpand, nodeMarks } from './context/overlay';
import { toFlow, type MapEdge, type MapNode } from './graph/flow';
import { applyLayout, computeLayout } from './graph/layout';
import { GraphIndex } from './graph/model';
import { collapseFile, emptyView, project, type Filters, type ViewState } from './graph/projection';
import { ActionsContext, type MapActions, type Selection } from './map/actions';
import { MapView } from './map/MapView';
import { EdgeDetails, NodeInspector, PathInspector } from './ui/Details';
import { ErrorPanel } from './ui/ErrorPanel';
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
  const [leftTab, setLeftTab] = useState<'files' | 'error' | 'agent'>('files');
  // Phase 3 context layers: the mapping (nodes + call path) and the slice overlay are separate.
  const [ctx, setCtx] = useState<{ mapping: Mapping | null; slice: Slice | null }>({ mapping: null, slice: null });
  const [showSlice, setShowSlice] = useState(false);
  // Phase 4 agent layer: separate from the error mapping and the slice.
  const [agentDetail, setAgentDetail] = useState<SessionDetail | null>(null);
  const [showAgent, setShowAgent] = useState(false);

  useEffect(() => {
    Promise.all([api.graph(), api.health()])
      .then(([doc, h]) => {
        setG(new GraphIndex(doc));
        setHealth(h);
      })
      .catch((e) => setLoadError(String(e?.message ?? e)));
  }, []);

  // Phase 4: a refresh replaces the graph; follow it by watching graph_version.
  const reloadGraph = useCallback(async () => {
    const [doc, h] = await Promise.all([api.graph(), api.health()]);
    setG(new GraphIndex(doc));
    setHealth(h);
  }, []);
  useEffect(() => {
    if (!health?.agent_routes) return;
    const t = setInterval(() => {
      api.health()
        .then((h) => {
          if (h.graph_version !== health.graph_version) reloadGraph().catch(() => undefined);
        })
        .catch(() => undefined);
    }, 2000);
    return () => clearInterval(t);
  }, [health, reloadGraph]);
  const onRefreshed = useCallback((r: RefreshReport) => {
    if (r.graph_version !== undefined && r.graph_version !== health?.graph_version) reloadGraph().catch(() => undefined);
  }, [health, reloadGraph]);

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

  /** Bring highlighted functions onto the map by expanding their files. */
  const expandFor = useCallback(
    (m: Mapping | null, s: Slice | null, withSlice: boolean) => {
      if (!g) return;
      const files = filesToExpand(g, m, s, withSlice);
      if (!files.length) return;
      setView((v) => {
        const next = new Set(v.expandedFiles);
        files.forEach((f) => next.add(f));
        return next.size === v.expandedFiles.size ? v : { ...v, expandedFiles: next };
      });
    },
    [g],
  );
  const onContextResult = useCallback(
    (m: Mapping | null, s: Slice | null) => {
      setCtx({ mapping: m, slice: s });
      expandFor(m, s, showSlice);
    },
    [expandFor, showSlice],
  );
  const onToggleSlice = useCallback(
    (on: boolean) => {
      setShowSlice(on);
      if (on) expandFor(ctx.mapping, ctx.slice, true);
    },
    [expandFor, ctx],
  );

  // The agent overlay shows the selected call's nodes, or the whole session's.
  const selectedCall =
    selection?.kind === 'agentcall' && agentDetail?.id === selection.session
      ? agentDetail.history.find((c) => c.seq === selection.seq)
      : undefined;
  const agentSet = useMemo(
    () => (selectedCall ? callNodes(selectedCall) : agentNodes(agentDetail)),
    [selectedCall, agentDetail],
  );
  const agentOn = showAgent || !!selectedCall;
  const agentExpandKey = agentOn ? [...agentSet.full, ...agentSet.relevant].sort().join('|') : '';
  useEffect(() => {
    if (!g || !agentExpandKey) return;
    const files = agentFilesToExpand(g, agentSet);
    if (!files.length) return;
    setView((v) => {
      const next = new Set(v.expandedFiles);
      files.forEach((f) => next.add(f));
      return next.size === v.expandedFiles.size ? v : { ...v, expandedFiles: next };
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [g, agentExpandKey]);

  const selectedMapNode = selection?.kind === 'node' ? mapNodeFor(selection.id) : null;
  const centerOn = useMemo(() => {
    if (!centerReq) return null;
    const id = mapNodeFor(centerReq.id);
    return id ? { id, nonce: centerReq.nonce } : null;
  }, [centerReq, mapNodeFor]);

  const displayed = useMemo(() => {
    if (!laid) return null;
    const selEdge = selection?.kind === 'edge' ? selection.id : null;
    const marks = nodeMarks(ctx.mapping, ctx.slice, showSlice, mapNodeFor);
    const pathKeys = callPathKeys(ctx.mapping);
    const sliceKeys = showSlice ? edgeKeys(ctx.slice?.relationships ?? []) : new Set<string>();
    const ag = agentOn ? agentMarks(agentSet, mapNodeFor) : new Map();
    const nodes = laid.nodes.map((n) => {
      const mk = marks.get(n.id);
      const am = ag.get(n.id);
      const cls = [
        mk?.certainty && `ctx-${mk.certainty}`, mk?.contains && 'ctx-contains', mk?.inSlice && 'ctx-slice',
        am === 'full' && 'ag-inspected', am === 'relevant' && 'ag-relevant', am === 'contains' && 'ag-contains',
      ].filter(Boolean).join(' ');
      const sel = n.id === selectedMapNode;
      if (!cls && sel === !!n.selected) return n;
      const data = mk || am ? { ...n.data, ...(mk ? { ctx: mk } : {}), ...(am ? { agent: am } : {}) } : n.data;
      return { ...n, selected: sel, className: cls || undefined, data };
    });
    const edges = laid.edges.map((e) => {
      const related = selectedMapNode !== null && (e.source === selectedMapNode || e.target === selectedMapNode);
      let extra = e.id === selEdge ? ' is-selected' : related ? ' is-related' : selectedMapNode ? ' is-dimmed' : '';
      if (e.data && carries(e.data.agg, pathKeys)) extra += ' is-callpath';
      if (e.data && carries(e.data.agg, sliceKeys)) extra += ' is-slice';
      return extra ? { ...e, className: `${e.className}${extra}`, selected: e.id === selEdge } : e;
    });
    return { nodes, edges };
  }, [laid, selection, selectedMapNode, ctx, showSlice, mapNodeFor, agentOn, agentSet]);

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
          <main className={`cm-main${treeOpen ? ' has-tree' : ''}${treeOpen && leftTab !== 'files' ? ' is-wide' : ''}`}>
            {treeOpen ? (
              <div className="cm-left">
                <div className="cm-tabs" role="tablist">
                  <button role="tab" aria-selected={leftTab === 'files'} className={leftTab === 'files' ? 'is-on' : ''}
                    data-testid="tab-files" onClick={() => setLeftTab('files')}>Files</button>
                  <button role="tab" aria-selected={leftTab === 'error'} className={leftTab === 'error' ? 'is-on' : ''}
                    data-testid="tab-error" onClick={() => setLeftTab('error')}>
                    Error{ctx.mapping ? ` (${ctx.mapping.matches.length})` : ''}
                  </button>
                  <button role="tab" aria-selected={leftTab === 'agent'} className={leftTab === 'agent' ? 'is-on' : ''}
                    data-testid="tab-agent" onClick={() => setLeftTab('agent')}>
                    Agent{agentDetail?.status === 'active' ? ' ●' : ''}
                  </button>
                </div>
                {leftTab === 'files' ? (
                  <FileTree activePath={activePath} onClose={() => setTreeOpen(false)} />
                ) : leftTab === 'agent' ? (
                  <AgentPanel agentRoutes={health.agent_routes === true} detail={agentDetail} onDetail={setAgentDetail}
                    selectedSeq={selection?.kind === 'agentcall' ? selection.seq : null}
                    onSelectCall={(session, seq) => setSelection({ kind: 'agentcall', session, seq })}
                    showOnMap={showAgent} onShowOnMap={setShowAgent} onRefreshed={onRefreshed} onClose={() => setTreeOpen(false)} />
                ) : (
                  <ErrorPanel g={g} engineOn={health.context_engine !== false} mapping={ctx.mapping} slice={ctx.slice}
                    showSlice={showSlice} onResult={onContextResult} onToggleSlice={onToggleSlice} onClose={() => setTreeOpen(false)} />
                )}
              </div>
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
              {agentOn && (
                <div className="ag-key" data-testid="agent-key">
                  <div><b>Agent context</b>{selectedCall ? ` · call #${selectedCall.seq}` : ' · whole session'}</div>
                  <span><span className="cm-ag cm-ag-full">full</span> source returned</span>
                  <span><span className="cm-ag cm-ag-relevant">seen</span> returned as related</span>
                  <span><span className="cm-ag cm-ag-contains">agent inside</span> collapsed container</span>
                </div>
              )}
            </div>
            <aside className="cm-side" data-testid="side-panel">
              {selection?.kind === 'node' && <NodeInspector g={g} sel={selection} />}
              {selection?.kind === 'path' && <PathInspector path={selection.path} />}
              {selection?.kind === 'agentcall' && <CallInspector g={g} session={selection.session} call={selectedCall} />}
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
