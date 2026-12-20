// Agent Activity: sessions, history, token figures, usage import, refresh. Read-only
// with respect to the project: nothing here edits files or runs project code.

import { useCallback, useEffect, useRef, useState } from 'react';

import { agentApi, ApiError, type RefreshReport, type SessionDetail, type SessionSummary } from '../api';
import { fmtInt, inputSummary } from './overlay';
import { TokenFigures } from './TokenFigures';

const POLL_MS = 1000;

interface Props {
  agentRoutes: boolean;
  detail: SessionDetail | null;
  onDetail(d: SessionDetail | null): void;
  selectedSeq: number | null;
  onSelectCall(session: string, seq: number): void;
  showOnMap: boolean;
  onShowOnMap(on: boolean): void;
  onRefreshed(r: RefreshReport): void;
  onClose(): void;
}

function when(iso: string | null): string {
  return iso ? iso.replace('T', ' ').replace(/\+00:00$|Z$/, ' UTC') : '—';
}

export function AgentPanel(p: Props) {
  const [auth, setAuth] = useState<{ authenticated: boolean; agent_routes: boolean } | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [graph, setGraph] = useState<{ graph_revision: string; analysed_at: string; languages: string[] } | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshRep, setRefreshRep] = useState<RefreshReport | null>(null);
  const [usageText, setUsageText] = useState('');
  const [usageName, setUsageName] = useState('');
  const [usageMsg, setUsageMsg] = useState<string | null>(null);
  const { onDetail } = p;
  const pickedRef = useRef<string | null>(null);
  pickedRef.current = picked;

  useEffect(() => {
    agentApi.whoami().then(setAuth).catch((e) => setErr(String(e?.message ?? e)));
  }, []);

  const poll = useCallback(async () => {
    try {
      const s = await agentApi.sessions();
      setSessions(s.sessions);
      setGraph(s.graph);
      const id = pickedRef.current ?? s.active ?? s.sessions[0]?.id ?? null;
      if (id !== pickedRef.current) setPicked(id);
      onDetail(id ? await agentApi.session(id) : null);
      setErr(null);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setAuth((a) => (a ? { ...a, authenticated: false } : a));
      else setErr(String((e as Error)?.message ?? e));
    }
  }, [onDetail]);

  useEffect(() => {
    if (!auth?.authenticated) return;
    poll();
    const t = setInterval(poll, POLL_MS);
    return () => clearInterval(t);
  }, [auth, poll, picked]);

  const d = p.detail && p.detail.id === picked ? p.detail : null;

  async function refresh() {
    setRefreshing(true);
    try {
      const r = await agentApi.refresh();
      setRefreshRep(r);
      p.onRefreshed(r);
    } catch (e) {
      setErr(String((e as Error)?.message ?? e));
    } finally {
      setRefreshing(false);
    }
  }

  async function endSession() {
    if (!d) return;
    try {
      await agentApi.end(d.id);
      await poll();
    } catch (e) {
      setErr(String((e as Error)?.message ?? e));
    }
  }

  async function importUsage() {
    if (!d || !usageText.trim()) return;
    try {
      const r = await agentApi.usage(d.id, usageText, usageName);
      setUsageMsg(`imported: ${r.usage.source}${r.usage.model ? `, ${r.usage.model}` : ''}`);
      setUsageText('');
      setUsageName('');
      await poll();
    } catch (e) {
      setUsageMsg(`not imported: ${(e as Error)?.message ?? e}`);
    }
  }

  function readFile(f: File | undefined) {
    if (!f) return;
    setUsageName(f.name);
    f.text().then(setUsageText);
  }

  const head = (
    <div className="cm-tree-hd">
      <span>Agent activity</span>
      <button className="cm-icon-btn" onClick={p.onClose} title="Hide panel" aria-label="Hide panel">«</button>
    </div>
  );

  if (!p.agentRoutes || (auth && !auth.agent_routes)) {
    return (
      <div className="ag-panel" data-testid="agent-panel">
        {head}
        <div className="cm-pad cm-muted">Agent connections are off: this workspace was not started with <code>codemind start</code>.</div>
      </div>
    );
  }
  if (auth && !auth.authenticated) {
    return (
      <div className="ag-panel" data-testid="agent-panel">
        {head}
        <div className="cm-pad ag-signin" data-testid="agent-signin">
          <p><b>Not signed in.</b> The map and source stay available read-only.</p>
          <p className="cm-muted">To see agent sessions, open the one-time sign-in link that <code>codemind start</code> printed
            (or start it without <code>--no-open</code>; the browser is then signed in automatically).</p>
        </div>
      </div>
    );
  }

  return (
    <div className="ag-panel" data-testid="agent-panel">
      {head}
      <div className="ag-body">
        {err && <div className="cm-err-note ag-err">{err}</div>}

        <section className="ag-graph" data-testid="agent-graph">
          <div>
            <div className="ag-k">graph</div>
            <div className="ag-mono">{graph?.graph_revision ?? '…'}</div>
            <div className="cm-small cm-muted">analysed {when(graph?.analysed_at ?? null)}</div>
          </div>
          <button className="cm-primary" disabled={refreshing} onClick={refresh} data-testid="refresh-graph"
            title="Re-analyse the project (parsing only; nothing is written or executed)">
            {refreshing ? 'Refreshing…' : 'Refresh graph'}
          </button>
        </section>
        {refreshRep && (
          <div className="cm-err-note" data-testid="refresh-report">
            {refreshRep.changed ? `${refreshRep.graph_revision_before} → ${refreshRep.graph_revision_after}` : 'No change'} ·
            files +{refreshRep.files.added.length} −{refreshRep.files.removed.length} ~{refreshRep.files.modified.length} ·
            nodes +{refreshRep.graph_change.nodes.added.length} −{refreshRep.graph_change.nodes.removed.length} ~
            {refreshRep.graph_change.nodes.changed.length} · {refreshRep.duration_ms} ms
          </div>
        )}

        {sessions.length === 0 ? (
          <div className="cm-pad cm-muted ag-empty" data-testid="agent-empty">
            <p>No agent has connected yet.</p>
            <p>Connect an MCP agent with <code>codemind serve-agent --root &lt;project&gt;</code> (see the README).</p>
          </div>
        ) : (
          <>
            <section className="ag-session">
              <select value={picked ?? ''} onChange={(e) => setPicked(e.target.value)} data-testid="session-picker">
                {sessions.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.id} · {s.client.name ?? 'unknown client'} · {s.status} · {s.calls} calls
                  </option>
                ))}
              </select>
              {d && (
                <div className="ag-meta">
                  <span className={`ag-status ag-status-${d.status}`} data-testid="session-status">{d.status}</span>
                  <span className="cm-small">{d.client.name ?? 'unknown client'}{d.client.version ? ` ${d.client.version}` : ''}</span>
                  <span className="cm-small cm-muted">since {when(d.created_at)}</span>
                  {d.status === 'active' ? (
                    <button className="ag-end" onClick={endSession} data-testid="end-session"
                      title="Revoke this session's token; further calls are refused">End session</button>
                  ) : (
                    <span className="cm-small cm-muted">{d.ended_reason?.replaceAll('_', ' ')}</span>
                  )}
                </div>
              )}
            </section>

            {d && d.stale_files.length > 0 && (
              <div className="ag-stale" data-testid="stale-files">
                <b>{d.stale_files.length} file{d.stale_files.length === 1 ? '' : 's'} changed since analysis.</b> Results for them are
                flagged stale. Refresh the graph to re-analyse.
                <ul>{d.stale_files.slice(0, 5).map((s) => <li key={s.path}><code>{s.path}</code> {s.reason.replaceAll('_', ' ')}</li>)}</ul>
              </div>
            )}

            {d && (
              <>
                <label className="cm-err-toggle">
                  <input type="checkbox" checked={p.showOnMap} onChange={(e) => p.onShowOnMap(e.target.checked)}
                    data-testid="agent-overlay-toggle" />
                  Show agent context on the map
                  <span className="cm-muted cm-small">({d.inspected.length} full · {d.relevant.length} seen)</span>
                </label>

                <TokenFigures f={d.figures} />

                <section className="cm-err-sec">
                  <div className="ag-k">history ({d.history.length})</div>
                  {d.history.length === 0 && <div className="cm-small cm-muted">No tool calls yet.</div>}
                  <ol className="ag-history" data-testid="agent-history">
                    {[...d.history].reverse().map((c) => (
                      <li key={c.seq}>
                        <button className={`ag-call${c.seq === p.selectedSeq ? ' is-on' : ''}${c.status === 'error' ? ' is-error' : ''}`}
                          onClick={() => p.onSelectCall(d.id, c.seq)} data-testid={`call-${c.seq}`}>
                          <span className="ag-seq">#{c.seq}</span>
                          <span className="ag-tool">{c.tool}</span>
                          {c.status === 'error' && <span className="cm-cert cm-cert-unmatched">{c.error_code}</span>}
                          <span className="ag-tok">≈ {fmtInt(c.sizes.est_tokens)}</span>
                          <span className="ag-sum">{c.summary}</span>
                          <span className="ag-in">{inputSummary(c.input)}</span>
                        </button>
                      </li>
                    ))}
                  </ol>
                </section>

                <section className="cm-err-sec ag-usage" data-testid="usage-import">
                  <div className="ag-k">import agent usage report</div>
                  <div className="cm-small cm-muted">
                    Claude Code result JSON (<code>--output-format json</code> / <code>stream-json</code>), a Claude Code transcript (.jsonl),
                    or generic JSON <code>{'{input_tokens, output_tokens, cache_read_tokens, cache_write_tokens}'}</code>.
                  </div>
                  <input type="file" accept=".json,.jsonl,.txt" onChange={(e) => readFile(e.target.files?.[0])} />
                  <textarea className="cm-err-input ag-usage-input" value={usageText} onChange={(e) => setUsageText(e.target.value)}
                    placeholder="…or paste the report here" />
                  <div className="cm-err-actions">
                    <button className="cm-primary" disabled={!usageText.trim()} onClick={importUsage}>Import</button>
                    {usageMsg && <span className="cm-small">{usageMsg}</span>}
                  </div>
                </section>
                {d.log_path && <div className="cm-small cm-muted ag-log">log: <code>{d.log_path}</code></div>}
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}
