import { memo, type MouseEvent } from 'react';
import { Handle, Position, type NodeProps } from '@xyflow/react';

import { INNER_HANDLE, type MapNode } from '../graph/flow';
import type { RuntimeStatus } from '../graph/types';
import { useActions } from './actions';

function Handles({ inner = false }: { inner?: boolean }) {
  return (
    <>
      <Handle type="target" position={Position.Left} isConnectable={false} className="cm-handle" />
      <Handle type="source" position={Position.Right} isConnectable={false} className="cm-handle" />
      {inner && (
        <>
          {/* group <-> own contents: leave from / arrive at the header's inner edge */}
          <Handle id={INNER_HANDLE} type="source" position={Position.Left} isConnectable={false}
            className="cm-handle cm-handle-inner" style={{ top: 30, left: 6 }} />
          <Handle id={INNER_HANDLE} type="target" position={Position.Left} isConnectable={false}
            className="cm-handle cm-handle-inner" style={{ top: 30, left: 6 }} />
        </>
      )}
    </>
  );
}

/** Extension point: runtime status badge (never rendered in Phase 2). */
function StatusBadge({ status }: { status?: RuntimeStatus }) {
  return status ? <span className={`cm-status cm-status-${status}`}>{status.replace('_', ' ')}</span> : null;
}

/** Phase 3: certainty of an error mapping on this node (candidates are styled as candidates). */
function CtxBadge({ data }: { data: MapNode["data"] }) {
  const c = data.ctx?.certainty;
  if (c) return <span className={`cm-cert cm-cert-${c}`} data-certainty={c} title={`Error mapping: ${c}`}>{c}</span>;
  if (data.ctx?.contains) return <span className="cm-cert cm-cert-contains" title="Contains mapped functions">mapped inside</span>;
  return null;
}

/** Phase 4: what the connected agent received for this node. */
function AgentBadge({ data }: { data: MapNode["data"] }) {
  if (data.agent === 'full') return <span className="cm-ag cm-ag-full" data-agent="full" title="The agent received this function's source">full</span>;
  if (data.agent === 'relevant') return <span className="cm-ag cm-ag-relevant" data-agent="relevant" title="Returned to the agent as related (no full source)">seen</span>;
  if (data.agent === 'contains') return <span className="cm-ag cm-ag-contains" data-agent="contains" title="Contains functions returned to the agent">agent inside</span>;
  return null;
}

function EntryBadge({ on }: { on: boolean }) {
  return on ? <span className="cm-entry" title="Entry point">entry</span> : null;
}

function stop(fn: () => void) {
  return (e: MouseEvent) => {
    e.stopPropagation();
    fn();
  };
}

export const FileNode = memo(function FileNode({ id, data, selected }: NodeProps<MapNode>) {
  const actions = useActions();
  return (
    <div className={`cm-node cm-file${selected ? ' is-selected' : ''}`} data-node-id={id} title={data.gnode.file ?? ''}>
      <Handles />
      <div className="cm-row">
        <span className="cm-kind cm-kind-file">file</span>
        <span className="cm-name">{data.label}</span>
        <EntryBadge on={data.entry} />
        <CtxBadge data={data} />
        <AgentBadge data={data} />
        <StatusBadge status={data.status} />
        {(() => {
          const empty = !!data.counts && data.counts.functions + data.counts.classes === 0;
          return (
            <button className="cm-btn nodrag nopan" disabled={empty}
              title={empty ? 'No classes or functions in this file' : data.expanded ? 'Collapse file' : 'Show classes and functions'}
              aria-label={`${data.expanded ? 'Collapse' : 'Expand'} ${data.label}`}
              onClick={stop(() => actions.toggleFile(id))}>{data.expanded ? '−' : '+'}</button>
          );
        })()}
      </div>
      <div className="cm-sub">
        <span className="cm-dir">{data.sublabel || './'}</span>
        {data.counts && <span className="cm-counts">{data.counts.functions} fn · {data.counts.classes} cls</span>}
      </div>
    </div>
  );
});

export const FileGroupNode = memo(function FileGroupNode({ id, data, selected }: NodeProps<MapNode>) {
  const actions = useActions();
  return (
    <div className={`cm-group cm-file-group${selected ? ' is-selected' : ''}${data.expanded ? '' : ' is-partial'}`} data-node-id={id}>
      <Handles inner />
      <div className="cm-group-hd">
        <span className="cm-kind cm-kind-file">file</span>
        <span className="cm-name">{data.label}</span>
        <span className="cm-dir">{data.sublabel}</span>
        <EntryBadge on={data.entry} />
        <CtxBadge data={data} />
        <AgentBadge data={data} />
        {data.expanded ? (
          <button className="cm-btn nodrag nopan" title="Collapse file" aria-label={`Collapse ${data.label}`}
            onClick={stop(() => actions.toggleFile(id))}>−</button>
        ) : (
          <button className="cm-btn cm-btn-text nodrag nopan" title="Show all classes and functions"
            onClick={stop(() => actions.toggleFile(id))}>show all</button>
        )}
      </div>
    </div>
  );
});

export const ClassGroupNode = memo(function ClassGroupNode({ id, data, selected }: NodeProps<MapNode>) {
  const actions = useActions();
  return (
    <div className={`cm-group cm-class-group${selected ? ' is-selected' : ''}${data.focused ? ' is-focused' : ''}`} data-node-id={id}>
      <Handles inner />
      <div className="cm-group-hd">
        <span className="cm-kind cm-kind-class">class</span>
        <span className="cm-name">{data.label}</span>
        <EntryBadge on={data.entry} />
        <CtxBadge data={data} />
        <AgentBadge data={data} />
        <button className={`cm-btn nodrag nopan${data.focused ? ' is-on' : ''}`} title="Show direct callers and callees"
          onClick={stop(() => actions.toggleFocus(id))}>⇄</button>
      </div>
    </div>
  );
});

export const SymbolNode = memo(function SymbolNode({ id, data, selected }: NodeProps<MapNode>) {
  const actions = useActions();
  const kind = data.gnode.kind;
  return (
    <div
      className={`cm-node cm-symbol${selected ? ' is-selected' : ''}${data.focused ? ' is-focused' : ''}${data.pinned ? ' is-pinned' : ''}`}
      data-node-id={id}
      title={data.gnode.signature ?? data.label}
    >
      <Handles />
      <div className="cm-row">
        <span className={`cm-kind cm-kind-${kind}`}>{kind === 'function' ? 'fn' : kind}</span>
        <span className="cm-name">{data.label}</span>
        <EntryBadge on={data.entry} />
        <CtxBadge data={data} />
        <AgentBadge data={data} />
        <StatusBadge status={data.status} />
        <button className={`cm-btn nodrag nopan${data.focused ? ' is-on' : ''}`}
          title={data.focused ? 'Hide callers and callees' : 'Show direct callers and callees'}
          aria-label={`Callers and callees of ${data.label}`}
          onClick={stop(() => actions.toggleFocus(id))}>⇄</button>
      </div>
    </div>
  );
});

export const nodeTypes = {
  file: FileNode,
  fileGroup: FileGroupNode,
  classGroup: ClassGroupNode,
  symbol: SymbolNode,
};
