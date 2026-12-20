import { useEffect, useState } from 'react';
import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  useEdgesState,
  useNodesState,
  useReactFlow,
} from '@xyflow/react';

import type { MapEdge, MapNode } from '../graph/flow';
import { edgeTypes } from './AggEdge';
import { Legend } from './Legend';
import { nodeTypes } from './nodes';
import { useActions } from './actions';

interface Props {
  nodes: MapNode[];
  edges: MapEdge[];
  centerOn: { id: string; nonce: number } | null;
  layoutKey: number;
  onPaneClick(): void;
}

const FAR_ZOOM = 0.45;

const MINIMAP_COLORS: Record<string, string> = {
  file: '#c9cff8',
  fileGroup: '#eef0fd',
  classGroup: '#f3eefc',
  symbol: '#9aa5f0',
};

export function MapView({ nodes: inNodes, edges: inEdges, centerOn, layoutKey, onPaneClick }: Props) {
  const actions = useActions();
  const rf = useReactFlow<MapNode, MapEdge>();
  const [nodes, setNodes, onNodesChange] = useNodesState<MapNode>(inNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState<MapEdge>(inEdges);
  // Far zoom: edge labels are unreadable and only add clutter, so hide them.
  const [far, setFar] = useState(false);

  useEffect(() => setNodes(inNodes), [inNodes, setNodes]);
  useEffect(() => setEdges(inEdges), [inEdges, setEdges]);

  // Fit everything after each fresh layout, unless a specific node is targeted.
  useEffect(() => {
    if (centerOn) return;
    const t = setTimeout(() => rf.fitView({ padding: 0.15, duration: 300, maxZoom: 1.1 }), 30);
    return () => clearTimeout(t);
  }, [layoutKey]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!centerOn) return;
    const t = setTimeout(
      () => rf.fitView({ nodes: [{ id: centerOn.id }], padding: 0.8, duration: 450, maxZoom: 1.25 }),
      60,
    );
    return () => clearTimeout(t);
  }, [centerOn, layoutKey, rf]);

  return (
    <ReactFlow<MapNode, MapEdge>
      nodes={nodes}
      edges={edges}
      onNodesChange={onNodesChange}
      onEdgesChange={onEdgesChange}
      nodeTypes={nodeTypes}
      edgeTypes={edgeTypes}
      onNodeClick={(_, n) => actions.selectNode(n.id)}
      onNodeDoubleClick={(_, n) => {
        if (n.data.gnode.kind === 'file') actions.toggleFile(n.id);
        else actions.toggleFocus(n.id);
      }}
      onEdgeClick={(_, e) => actions.selectEdge(e.id)}
      onPaneClick={onPaneClick}
      onMove={(_, vp) => {
        const next = vp.zoom < FAR_ZOOM;
        if (next !== far) setFar(next);
      }}
      className={far ? 'cm-far' : ''}
      nodesConnectable={false}
      elementsSelectable
      deleteKeyCode={null}
      minZoom={0.05}
      maxZoom={2.5}
      onlyRenderVisibleElements={nodes.length > 400}
      proOptions={{ hideAttribution: true }}
    >
      <Background gap={22} size={1} color="#d4d8e0" />
      <Controls showInteractive={false} position="bottom-right" />
      <MiniMap
        pannable
        zoomable
        position="top-right"
        nodeColor={(n) => MINIMAP_COLORS[n.type ?? 'file'] ?? '#ccc'}
        nodeStrokeWidth={2}
        ariaLabel="Minimap"
      />
      <Legend />
    </ReactFlow>
  );
}
