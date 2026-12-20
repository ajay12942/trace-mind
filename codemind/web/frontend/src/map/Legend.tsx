import { Panel } from '@xyflow/react';

function Line({ cls }: { cls: string }) {
  return (
    <svg width="44" height="10" className={`cm-legend-line ${cls}`} aria-hidden="true">
      <line x1="2" y1="5" x2="42" y2="5" />
    </svg>
  );
}

export function Legend() {
  return (
    <Panel position="bottom-left" className="cm-legend" data-testid="legend">
      <details open>
      <summary className="cm-legend-title">Legend</summary>
      <div className="cm-legend-row"><Line cls="lg-static" /> static: confirmed from code</div>
      <div className="cm-legend-row"><Line cls="lg-inferred" /> inferred: heuristic, labelled</div>
      <div className="cm-legend-row"><Line cls="lg-mixed" /> mixed: some inferred (see label)</div>
      <div className="cm-legend-row cm-legend-reserved"><Line cls="lg-observed" /> observed: runtime (not in this phase)</div>
      <div className="cm-legend-sep" />
      <div className="cm-legend-row"><Line cls="lg-calls" /> calls</div>
      <div className="cm-legend-row"><Line cls="lg-imports" /> imports</div>
      <div className="cm-legend-row"><span className="cm-entry">entry</span> entry point</div>
      <div className="cm-legend-hint">+ expand file · ⇄ callers &amp; callees · click an edge for its call sites</div>
      </details>
    </Panel>
  );
}
