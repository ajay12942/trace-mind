import { useEffect, useMemo, useState } from 'react';

import { api, type NodeDetails as NodeDetailsData, type RelatedEntry } from '../api';
import type { GraphIndex } from '../graph/model';
import type { AggregatedEdge, Provenance, Site } from '../graph/types';
import { shortName, useActions } from '../map/actions';
import { callSiteMarks, innermostAt, nodeLines } from '../source/lines';
import { SourceView, type ScrollTarget } from '../source/SourceView';

export function ProvBadge({ p, reason }: { p: Provenance; reason?: string }) {
  if (p === 'static') return <span className="cm-prov cm-prov-static" title="Confirmed from syntax and resolved symbols">static</span>;
  return (
    <span className={`cm-prov cm-prov-${p}`} title={reason ? `Heuristic: ${reason}` : 'Not confirmed'}>
      {p}{reason ? ` · ${reason.replace(/_/g, ' ')}` : ''}
    </span>
  );
}

function SiteLink({ site, onOpen }: { site: Site | null; onOpen(site: Site): void }) {
  if (!site) return <span className="cm-muted">—</span>;
  return (
    <button className="cm-link cm-site" onClick={() => onOpen(site)} title="Open this call site">
      {site.file}:{site.line}
    </button>
  );
}

export function EdgeDetails({ g, agg, onOpenSite }: { g: GraphIndex; agg: AggregatedEdge; onOpenSite(site: Site, nodeId: string): void }) {
  const actions = useActions();
  const name = (id: string) => (g.node(id)?.kind === 'file' ? g.node(id)?.file ?? id : shortName(id));
  return (
    <section className="cm-details" data-testid="edge-details">
      <div className="cm-details-hd">
        <div className="cm-details-title">
          {name(agg.from)} <span className="cm-arrow">→</span> {name(agg.to)}
        </div>
        <div className="cm-details-sub">
          {agg.kind} · {agg.count} underlying edge{agg.count === 1 ? '' : 's'} ·{' '}
          <span className={`cm-style cm-style-${agg.style}`}>{agg.style}</span>
        </div>
        <div className="cm-breakdown">
          <span className="cm-prov cm-prov-static">{agg.provenance.static} static</span>
          <span className="cm-prov cm-prov-inferred">{agg.provenance.inferred} inferred</span>
          <span className="cm-prov cm-prov-observed">{agg.provenance.observed} observed</span>
        </div>
      </div>
      <ul className="cm-underlying" aria-label="Underlying edges">
        {agg.underlying.map((u) => (
          <li key={u.edge_id} data-edge-id={u.edge_id} className={`cm-underlying-item cm-prov-row-${u.provenance}`}>
            <div className="cm-underlying-ends">
              <button className="cm-link" title="caller" onClick={() => actions.selectNode(u.from, { center: true })}>{name(u.from)}</button>
              <span className="cm-arrow">→</span>
              <button className="cm-link" title="callee" onClick={() => actions.selectNode(u.to, { center: true })}>{name(u.to)}</button>
            </div>
            <div className="cm-underlying-meta">
              <span className="cm-muted">{u.kind}</span>
              <ProvBadge p={u.provenance} reason={u.reason} />
              {u.callee && u.provenance !== 'static' && <code className="cm-callee" title="Call expression">{u.callee}</code>}
              <SiteLink site={u.site} onOpen={(s) => onOpenSite(s, u.from)} />
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function RelatedList({ title, items, side }: { title: string; items: RelatedEntry[]; side: 'from' | 'to' }) {
  const actions = useActions();
  if (!items.length) return null;
  return (
    <div className="cm-related">
      <div className="cm-related-title">{title} ({items.length})</div>
      <ul>
        {items.map((r) => {
          const external = r.node.kind === 'external';
          return (
            <li key={r.edge_id} className={`cm-related-item cm-prov-row-${r.provenance}`} data-provenance={r.provenance}>
              {external ? (
                <span className="cm-external" title="Outside the project">{r.node.name}</span>
              ) : (
                <button className="cm-link" onClick={() => actions.selectNode(r.node.id, { center: true, line: side === 'from' ? r.site?.line : undefined })}>
                  {r.node.kind === 'file' ? r.node.file : shortName(r.node.id)}
                </button>
              )}
              <ProvBadge p={r.provenance} reason={r.reason} />
              {r.site && <span className="cm-muted cm-line">line {r.site.line}</span>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function Relations({ id }: { id: string }) {
  const [data, setData] = useState<NodeDetailsData | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    setData(null);
    setError(null);
    api.node(id).then((d) => live && setData(d)).catch((e) => live && setError(String(e.message ?? e)));
    return () => {
      live = false;
    };
  }, [id]);
  if (error) return <div className="cm-relations cm-error">{error}</div>;
  if (!data) return <div className="cm-relations cm-muted cm-pad">Loading callers and callees…</div>;
  const empty = !data.callers.length && !data.callees.length && !data.imports.length && !data.imported_by.length;
  return (
    <div className="cm-relations" data-testid="relations">
      <RelatedList title="Callers" items={data.callers} side="from" />
      <RelatedList title="Callees" items={data.callees} side="to" />
      <RelatedList title="Imports" items={data.imports} side="to" />
      <RelatedList title="Imported by" items={data.imported_by} side="from" />
      {empty && <div className="cm-muted cm-pad">No calls or imports recorded for this node.</div>}
    </div>
  );
}

interface InspectorProps {
  g: GraphIndex;
  sel: { id: string; line?: number; nonce: number; scroll?: 'range' | 'nearest' };
}

/** Header, source with the node's range highlighted, then callers and callees. */
export function NodeInspector({ g, sel }: InspectorProps) {
  const actions = useActions();
  const n = g.node(sel.id);
  const fileId = n ? g.fileOf(n.id) : null;
  const path = n?.file ?? null;
  const marks = useMemo(() => (path ? callSiteMarks(g, path) : undefined), [g, path]);
  if (!n) return <div className="cm-muted cm-pad">Unknown node {sel.id}</div>;
  const range = nodeLines(n);
  const line = sel.line ?? range?.[0];
  const scrollTo: ScrollTarget | null = line
    ? { line, mode: sel.scroll === 'nearest' ? 'nearest' : sel.line ? 'center' : 'start', nonce: sel.nonce }
    : null;
  const onLineClick = (ln: number) => {
    if (!fileId) return;
    const target = innermostAt(g, fileId, ln) ?? fileId;
    actions.selectNode(target, { center: true, line: ln, scroll: 'nearest' });
  };
  return (
    <section className="cm-details cm-inspector" data-testid="node-details" data-node-id={n.id}>
      <div className="cm-details-hd">
        <div className="cm-details-title">
          <span className={`cm-kind cm-kind-${n.kind}`}>{n.kind === 'function' ? 'fn' : n.kind}</span>{' '}
          <span data-testid="node-name">{n.kind === 'file' ? n.file : shortName(n.id)}</span>
          {n.entry_point && <span className="cm-entry">entry</span>}
        </div>
        {n.signature && <code className="cm-signature" data-testid="signature">{n.signature}</code>}
        {range && (
          <div className="cm-details-sub" data-testid="node-range">
            {n.file} · lines {range[0]}–{range[1]}
          </div>
        )}
      </div>
      {path ? (
        <SourceView path={path} range={range} mark={sel.line ?? null} scrollTo={scrollTo} gutter={marks} onLineClick={onLineClick} />
      ) : (
        <div className="cm-muted cm-pad">This node has no source location.</div>
      )}
      <Relations id={n.id} />
    </section>
  );
}

/** A project file that is not in the graph (opened from the file tree). */
export function PathInspector({ path }: { path: string }) {
  return (
    <section className="cm-details cm-inspector" data-testid="path-details">
      <div className="cm-details-hd">
        <div className="cm-details-title">
          <span className="cm-kind cm-kind-text">file</span> {path}
        </div>
        <div className="cm-details-sub">Not part of the graph: no functions or relationships were extracted from it.</div>
      </div>
      <SourceView path={path} />
    </section>
  );
}
