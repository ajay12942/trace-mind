import { useState, type ReactNode } from 'react';

import { api, type Certainty, type Frame, type Mapping, type Match, type Ref, type Slice, type SliceItem } from '../api';
import type { GraphIndex } from '../graph/model';
import { shortName, useActions } from '../map/actions';
import { ProvBadge } from './Details';

/** One retrieval session per page load: everything the panel is given is logged under it. */
export const UI_SESSION = `ui-${Math.random().toString(36).slice(2, 10)}`;

interface Props {
  g: GraphIndex;
  engineOn: boolean;
  mapping: Mapping | null;
  slice: Slice | null;
  showSlice: boolean;
  onResult(m: Mapping | null, s: Slice | null): void;
  onToggleSlice(on: boolean): void;
  onClose(): void;
}

const CERT_TITLE: Record<Certainty, string> = {
  direct: 'Direct: the trace gives a file and line inside this function',
  symbol: 'Symbol: matched by name only; not confirmed by a line',
  candidate: 'Candidate: found by text search; a possible match, not a confirmed source',
  selected: 'Selected by you',
};

export function CertBadge({ c, score, of }: { c: Certainty; score?: number | null; of?: number }) {
  const extra = c === 'candidate' && score != null ? ` · ${score.toFixed(2)}` : of && of > 1 ? ` · 1 of ${of}` : '';
  return (
    <span className={`cm-cert cm-cert-${c}`} title={CERT_TITLE[c]} data-certainty={c}>
      {c}
      {extra}
    </span>
  );
}

function StatusBadge({ f }: { f: Frame }) {
  if (f.status === 'external')
    return <span className="cm-cert cm-cert-external" title="Outside the project: not mapped">external · {f.external_reason}</span>;
  if (f.status === 'unmatched') return <span className="cm-cert cm-cert-unmatched" title="Could not be mapped">unmatched</span>;
  return <CertBadge c={f.certainty!} of={f.matches.length} />;
}

export function ErrorPanel({ g, engineOn, mapping, slice, showSlice, onResult, onToggleSlice, onClose }: Props) {
  const actions = useActions();
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fileNodeFor = (path: string) => g.doc.nodes.find((n) => n.kind === 'file' && n.file === path)?.id ?? null;

  /** Jump to source: the node at a line, else the file at a line, else the raw file. */
  const open = (node: string | null, ref: Ref | null, line?: number | null) => {
    const ln = line ?? ref?.start ?? undefined;
    const n = node ? g.node(node) : undefined;
    if (n && n.kind !== 'external') return actions.selectNode(n.id, { center: true, line: ln });
    if (ref) {
      const fid = fileNodeFor(ref.file);
      if (fid) return actions.selectNode(fid, { center: true, line: ln });
      actions.openPath(ref.file);
    }
  };

  const run = async () => {
    if (!text.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const m = await api.mapError({ text });
      const s = m.matches.length ? await api.slice({ mapping: m, session: UI_SESSION }) : null;
      onResult(m, s);
    } catch (e) {
      setError(String((e as Error)?.message ?? e));
      onResult(null, null);
    } finally {
      setBusy(false);
    }
  };

  return (
    <nav className="cm-tree cm-errpanel" data-testid="error-panel" aria-label="Error panel">
      <div className="cm-tree-hd">
        <span>Error</span>
        <button className="cm-icon-btn" onClick={onClose} title="Hide the panel" aria-label="Hide the panel">«</button>
      </div>
      <div className="cm-err-body">
        {!engineOn && (
          <div className="cm-error">The context engine is not running, so errors cannot be mapped. Restart with <code>codemind start</code>.</div>
        )}
        <textarea
          className="cm-err-input"
          data-testid="error-input"
          aria-label="Paste an error, traceback or function name"
          placeholder="Paste a traceback, an error message or a function name"
          value={text}
          spellCheck={false}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => (e.key === 'Enter' && (e.ctrlKey || e.metaKey) ? void run() : undefined)}
        />
        <div className="cm-err-actions">
          <button className="cm-primary" data-testid="map-error" disabled={busy || !engineOn || !text.trim()} onClick={run}>
            {busy ? 'Mapping…' : 'Map error'}
          </button>
          {mapping && (
            <button className="cm-btn-text cm-link" onClick={() => { onResult(null, null); setText(''); }}>clear</button>
          )}
        </div>
        {error && <div className="cm-error">{error}</div>}
        {mapping && <Result g={g} m={mapping} open={open} />}
        {mapping && slice && (
          <SliceSection s={slice} show={showSlice} onToggle={onToggleSlice} open={open} />
        )}
      </div>
    </nav>
  );
}

function Result({ g, m, open }: { g: GraphIndex; m: Mapping; open(node: string | null, ref: Ref | null, line?: number | null): void }) {
  const exc = m.exception;
  const label = (id: string) => (g.node(id)?.kind === 'file' ? g.node(id)?.file ?? id : shortName(id));
  return (
    <div className="cm-err-result" data-testid="mapping" data-mode={m.input.mode}>
      {exc?.type && (
        <div className="cm-err-exc" title={exc.message ?? ''}>
          <b>{exc.type}</b>{exc.message ? `: ${exc.message}` : ''}
        </div>
      )}
      {m.input.mode === 'message' && (
        <div className="cm-err-note">No frames: results come from a text search and are <b>candidates</b>, not confirmed sources.</div>
      )}
      {m.frames.length > 0 && (
        <Section title={`Frames (${m.frames.length})`}>
          <ul className="cm-err-list" data-testid="frames">
            {m.frames.map((f) => (
              <li key={f.index} className={`cm-err-frame is-${f.status}`} data-frame={f.index} data-status={f.status}>
                <button
                  className="cm-err-row"
                  disabled={f.status !== 'mapped'}
                  onClick={() => open(f.matches[0] ?? null, null, f.certainty === 'direct' ? f.line : undefined)}
                  title={f.raw}
                >
                  <StatusBadge f={f} />
                  <span className="cm-err-fn">{f.function ?? '?'}</span>
                  <span className="cm-err-loc">{(f.resolved_file ?? f.file ?? '').split('/').slice(-2).join('/')}:{f.line}</span>
                </button>
                {f.warnings.length > 0 && <div className="cm-err-warn">{f.warnings.map((w) => w.replace(/_/g, ' ')).join(' · ')}</div>}
              </li>
            ))}
          </ul>
        </Section>
      )}
      {m.input.mode !== 'traceback' && m.matches.length > 0 && (
        <Section title={`Matches (${m.matches.length})`}>
          <ul className="cm-err-list" data-testid="matches">
            {m.matches.map((x: Match) => (
              <li key={x.node} className={`cm-err-match is-${x.certainty}`} data-certainty={x.certainty}>
                <button className="cm-err-row" onClick={() => open(x.node, x.ref)}>
                  <CertBadge c={x.certainty} score={x.score} of={x.certainty === 'symbol' ? m.matches.length : undefined} />
                  <span className="cm-err-fn">{label(x.node)}</span>
                </button>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {m.unmatched.length > 0 && (
        <Section title={`Unmatched (${m.unmatched.length})`}>
          <ul className="cm-err-list cm-err-unmatched" data-testid="unmatched">
            {m.unmatched.map((u, i) => (
              <li key={i}>
                <span className="cm-err-reason">{String(u.reason).replace(/_/g, ' ')}</span>{' '}
                <span className="cm-muted">{String(u.function ?? u.query ?? '')} {u.file ? `${u.file}:${u.line}` : ''}</span>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {(m.call_path.steps.length > 0 || m.call_path.gaps.length > 0) && (
        <Section title="Call path">
          <ol className="cm-err-path" data-testid="call-path">
            {m.call_path.steps.map((s, i) => (
              <li key={`s${i}`}>
                <button className="cm-link" onClick={() => open(s.from, null, s.edge.site?.line)}>{label(s.from)}</button>
                <span className="cm-arrow"> → </span>
                <button className="cm-link" onClick={() => open(s.to, null)}>{label(s.to)}</button>{' '}
                <ProvBadge p={s.edge.provenance} reason={s.edge.metadata?.reason as string | undefined} />
              </li>
            ))}
            {m.call_path.gaps.map((gp, i) => (
              <li key={`g${i}`} className="cm-err-gap">
                {label(gp.from)} <span className="cm-arrow">⋯</span> {label(gp.to)}{' '}
                <span className="cm-muted">no link: {gp.reason.replace(/_/g, ' ')}</span>
              </li>
            ))}
          </ol>
        </Section>
      )}
      {m.matches.length === 0 && <div className="cm-muted cm-small">Nothing in the project could be mapped.</div>}
    </div>
  );
}

function SliceSection({ s, show, onToggle, open }: {
  s: Slice; show: boolean; onToggle(on: boolean): void; open(node: string | null, ref: Ref | null, line?: number | null): void;
}) {
  return (
    <div className="cm-err-slice" data-testid="slice">
      <label className="cm-err-toggle">
        <input type="checkbox" data-testid="slice-toggle" checked={show} onChange={(e) => onToggle(e.target.checked)} />
        <span>Show slice overlay</span>
      </label>
      <div className="cm-muted cm-small">
        {s.totals.items} items · {s.totals.functions} functions · {s.totals.lines} lines
        {s.totals.cut > 0 && <> · <b>{s.totals.cut} cut by budget</b></>}
      </div>
      <ul className="cm-err-list" data-testid="slice-items">
        {s.items.map((it: SliceItem) => (
          <li key={it.key} className={`cm-slice-item kind-${it.kind}`} data-key={it.key}>
            <button className="cm-err-row" onClick={() => open(it.node, it.ref, it.highlight_line ?? it.ref.start)} title={it.signature ?? it.text ?? ''}>
              <span className="cm-slice-kind">{it.kind.replace('_', ' ')}</span>
              <span className="cm-err-fn">{it.node ? shortName(it.node) : it.text?.split('\n')[0]}</span>
              <span className="cm-err-loc">{it.ref.file.split('/').pop()}:{it.ref.start}{it.ref.end > it.ref.start ? `–${it.ref.end}` : ''}</span>
            </button>
            <div className="cm-slice-meta">
              {it.reason.map((r) => <span key={r} className="cm-reason">{r.replace('_', ' ')}</span>)}
              {it.certainty && <CertBadge c={it.certainty} />}
              {it.via && <ProvBadge p={it.via.provenance} reason={it.via.metadata?.reason as string | undefined} />}
            </div>
          </li>
        ))}
      </ul>
      {s.cut.length > 0 && (
        <details className="cm-small">
          <summary>{s.cut.length} cut by the budget</summary>
          <ul className="cm-err-list">
            {s.cut.map((c) => <li key={c.key} className="cm-muted">{c.node ? shortName(c.node) : c.key} ({c.limit.replace('_', ' ')})</li>)}
          </ul>
        </details>
      )}
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="cm-err-sec">
      <div className="cm-related-title">{title}</div>
      {children}
    </section>
  );
}
