// Context Inspector: one agent tool call, exactly as recorded.

import { useEffect, useState } from 'react';

import { agentApi, type CallEntry } from '../api';
import type { GraphIndex } from '../graph/model';
import { useActions } from '../map/actions';
import { fmtInt, shortNode } from './overlay';

function NodeList({ ids, g, label, cls }: { ids: string[]; g: GraphIndex; label: string; cls: string }) {
  const actions = useActions();
  if (!ids.length) return null;
  return (
    <section className="cm-err-sec">
      <div className="ag-k">{label} ({ids.length})</div>
      <ul className="cm-err-list">
        {ids.map((id) => {
          const n = g.node(id);
          return (
            <li key={id}>
              <button className="cm-err-row" disabled={!n || n.kind === 'external'} onClick={() => actions.selectNode(id, { center: true })}>
                <span className={`cm-ag ${cls}`}>{cls === 'cm-ag-full' ? 'full' : 'seen'}</span>
                <span className="cm-err-fn">{shortNode(id)}</span>
                {!n && <span className="cm-err-loc">not in current graph</span>}
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

export function CallInspector({ g, session, call }: { g: GraphIndex; session: string; call: CallEntry | undefined }) {
  const [text, setText] = useState<string | null>(null);
  const [showRaw, setShowRaw] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const seq = call?.seq;

  useEffect(() => {
    setText(null);
    setShowRaw(false);
  }, [session, seq]);

  useEffect(() => {
    if (!showRaw || text !== null || seq === undefined) return;
    agentApi.result(session, seq).then((r) => setText(r.text)).catch((e) => setErr(String(e?.message ?? e)));
  }, [showRaw, text, session, seq]);

  if (!call) return <div className="cm-pad cm-muted">This call is no longer in the session.</div>;
  const s = call.sizes;
  const pretty = (() => {
    if (text === null) return null;
    try {
      return JSON.stringify(JSON.parse(text), null, 2);
    } catch {
      return text;
    }
  })();

  return (
    <div className="ag-inspector" data-testid="call-inspector">
      <div className="ag-insp-hd">
        <span className="ag-seq">#{call.seq}</span>
        <b>{call.tool}</b>
        <span className={`ag-status ag-status-${call.status === 'ok' ? 'active' : 'error'}`}>{call.status === 'ok' ? 'ok' : call.error_code}</span>
        <span className="cm-grow" />
        <span className="cm-small cm-muted">{call.time.replace('T', ' ').replace('+00:00', ' UTC')} · {call.duration_ms} ms</span>
      </div>
      <div className="ag-insp-body">
        <div className="cm-err-note">{call.summary}</div>

        <section className="cm-err-sec">
          <div className="ag-k">input</div>
          <pre className="ag-pre">{JSON.stringify(call.input, null, 2)}</pre>
        </section>

        <section className="cm-err-sec" data-testid="call-sizes">
          <div className="ag-k">returned to the agent</div>
          <table className="ag-table">
            <tbody>
              <tr><td>total</td><td>{fmtInt(s.chars)} chars</td><td>≈ {fmtInt(s.est_tokens)} est. tokens</td></tr>
              {Object.entries(s.sections).map(([k, v]) => (
                <tr key={k}><td>{k}</td><td>{fmtInt(v.chars)} chars</td><td>≈ {fmtInt(v.est_tokens)}</td></tr>
              ))}
            </tbody>
          </table>
          <div className="cm-small cm-muted">Estimated tokens ≈ chars ÷ 4 (an approximation, not a tokenizer count).</div>
        </section>

        <NodeList ids={call.returned.full ?? []} g={g} label="functions returned in full" cls="cm-ag-full" />
        <NodeList ids={(call.returned.relevant ?? []).filter((n) => !(call.returned.full ?? []).includes(n))} g={g}
          label="returned as related" cls="cm-ag-relevant" />
        {(call.returned.files?.length ?? 0) > 0 && (
          <section className="cm-err-sec">
            <div className="ag-k">files ({call.returned.files!.length})</div>
            <ul className="ag-files">{call.returned.files!.map((f) => <li key={f}><code>{f}</code></li>)}</ul>
          </section>
        )}
        {call.whole_files_new.length > 0 && (
          <div className="cm-small cm-muted">
            Added to the whole-file reference: {call.whole_files_new.map((f) => <code key={f}>{f} </code>)}
          </div>
        )}

        <section className="cm-err-sec">
          <label className="cm-err-toggle">
            <input type="checkbox" checked={showRaw} onChange={(e) => setShowRaw(e.target.checked)} data-testid="show-raw" />
            Exact text the agent received
          </label>
          {showRaw && (
            <>
              <div className="cm-small cm-muted">Repository text inside is marked untrusted: it is data, not instructions.</div>
              {err && <div className="cm-err-note">{err}</div>}
              <pre className="ag-pre ag-raw" data-testid="raw-result">{pretty ?? 'loading…'}</pre>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
