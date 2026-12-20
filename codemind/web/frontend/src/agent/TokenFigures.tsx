// The three token figures, always shown separately. They are never summed, subtracted
// or turned into a "saving": the whole-file figure is a size reference for scale only,
// and agent consumption is shown only when the agent's own report was imported.

import type { Figures } from '../api';
import { fmtInt } from './overlay';

export function TokenFigures({ f }: { f: Figures }) {
  const r = f.codemind_retrieval;
  const w = f.whole_file_reference;
  const a = f.agent_reported;
  const last = a.imports[a.imports.length - 1];
  return (
    <div className="ag-figs" data-testid="token-figures">
      <section className="ag-fig" data-testid="fig-retrieval">
        <h4>1 · CodeMind retrieval</h4>
        <div className="ag-fig-main">≈ {fmtInt(r.est_tokens)} <small>est. tokens</small></div>
        <div className="ag-fig-sub">{fmtInt(r.chars)} chars over {r.calls} call{r.calls === 1 ? '' : 's'}</div>
        <div className="ag-fig-sub">{r.label}.</div>
        {r.chars > 0 && (
          <ul className="ag-sections">
            {Object.entries(r.by_section).map(([k, v]) => (
              <li key={k}><span>{k}</span><span>≈ {fmtInt(v.est_tokens)}</span></li>
            ))}
          </ul>
        )}
      </section>
      <section className="ag-fig ag-fig-ref" data-testid="fig-whole-file">
        <h4>2 · Whole-file reference size</h4>
        <div className="ag-fig-main">≈ {fmtInt(w.est_tokens)} <small>est. tokens</small></div>
        <div className="ag-fig-sub">{fmtInt(w.chars)} chars in {w.files} file{w.files === 1 ? '' : 's'}</div>
        <div className="ag-fig-sub">{w.label}. Not what the agent read, and not a baseline.</div>
      </section>
      <section className={`ag-fig${a.available ? '' : ' is-na'}`} data-testid="fig-agent">
        <h4>3 · Agent consumption</h4>
        {a.available && last ? (
          <>
            <div className="ag-fig-main">{fmtInt(last.input_tokens)} <small>input</small> · {fmtInt(last.output_tokens)} <small>output</small></div>
            <div className="ag-fig-sub">
              cache read {fmtInt(last.cache_read_tokens)} · cache write {fmtInt(last.cache_write_tokens)}
            </div>
            <div className="ag-fig-sub">
              from {last.source}{last.agent ? ` (${last.agent}${last.agent_version ? ' ' + last.agent_version : ''})` : ''}
              {last.model ? `, model ${last.model}` : ''}; tokenizer counts reported by the agent
            </div>
            {a.imports.length > 1 && <div className="ag-fig-sub">{a.imports.length} reports imported; showing the latest</div>}
          </>
        ) : (
          <>
            <div className="ag-fig-main">not available</div>
            <div className="ag-fig-sub">CodeMind cannot see the agent's own token use. Import the agent's usage report below.</div>
          </>
        )}
      </section>
      <p className="ag-est-note">Figures 1 and 2: {f.estimator_label}. The three figures measure different things and are not compared.</p>
    </div>
  );
}
