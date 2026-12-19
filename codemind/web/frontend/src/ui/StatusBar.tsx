import type { Health } from '../api';
import type { Projection } from '../graph/projection';

export function StatusBar({ health, proj, layouting }: { health: Health; proj: Projection; layouting: boolean }) {
  const c = health.counts;
  const hidden = proj.dropped.filtered_provenance + proj.dropped.hidden;
  return (
    <footer className="cm-statusbar" data-testid="statusbar">
      <span>{c.files} files</span>
      <span>{c.functions} functions</span>
      <span>{c.classes} classes</span>
      <span className="cm-sep" />
      <span>edges:</span>
      <span className="cm-prov cm-prov-static">{c.edges.static} static</span>
      <span className="cm-prov cm-prov-inferred">{c.edges.inferred} inferred</span>
      <span className="cm-prov cm-prov-observed">{c.edges.observed} observed</span>
      <span className="cm-sep" />
      <span>
        map: {proj.visible.size} nodes, {proj.edges.length} edges ({proj.underlyingTotal} underlying)
      </span>
      {hidden > 0 && <span className="cm-muted">{hidden} hidden by filters</span>}
      <span className="cm-grow" />
      {/* extension point: runtime / agent indicators go here in later phases */}
      <span className="cm-muted">{layouting ? 'laying out…' : `schema ${health.schema_version}`}</span>
    </footer>
  );
}
