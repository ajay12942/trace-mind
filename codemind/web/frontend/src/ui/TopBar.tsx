import { useMemo, useRef, useState } from 'react';

import type { GraphIndex } from '../graph/model';
import type { Filters } from '../graph/projection';
import { search } from '../graph/search';
import type { Provenance } from '../graph/types';
import { useActions } from '../map/actions';

interface Props {
  g: GraphIndex;
  filters: Filters;
  onFilters(f: Filters): void;
  projectName: string;
}

export function TopBar({ g, filters, onFilters, projectName }: Props) {
  return (
    <header className="cm-topbar">
      <div className="cm-brand">
        <b>CodeMind</b> <span className="cm-project" title={g.doc.project.root}>{projectName}</span>
      </div>
      <Search g={g} />
      <FilterBar g={g} filters={filters} onFilters={onFilters} />
    </header>
  );
}

function Search({ g }: { g: GraphIndex }) {
  const actions = useActions();
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const hits = useMemo(() => search(g, q), [g, q]);
  const input = useRef<HTMLInputElement>(null);

  const choose = (i: number) => {
    const hit = hits[i];
    if (!hit) return;
    actions.selectNode(hit.node.id, { center: true });
    setOpen(false);
    input.current?.blur();
  };

  return (
    <div className="cm-search">
      <input
        ref={input}
        type="search"
        placeholder="Search files and functions…"
        aria-label="Search files and functions"
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setOpen(true);
          setActive(0);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown') { setActive((a) => Math.min(a + 1, hits.length - 1)); e.preventDefault(); }
          else if (e.key === 'ArrowUp') { setActive((a) => Math.max(a - 1, 0)); e.preventDefault(); }
          else if (e.key === 'Enter') choose(active);
          else if (e.key === 'Escape') setOpen(false);
        }}
      />
      {open && q && (
        <ul className="cm-search-results" role="listbox">
          {hits.length === 0 && <li className="cm-empty">No matches</li>}
          {hits.map((h, i) => (
            <li
              key={h.node.id}
              role="option"
              aria-selected={i === active}
              className={i === active ? 'is-active' : ''}
              onMouseDown={(e) => { e.preventDefault(); choose(i); }}
              onMouseEnter={() => setActive(i)}
            >
              <span className={`cm-kind cm-kind-${h.node.kind}`}>{h.node.kind === 'function' ? 'fn' : h.node.kind}</span>
              <span className="cm-hit-name">{h.node.name}</span>
              <span className="cm-hit-path">{h.node.file}{h.node.range ? `:${h.node.range.start[0]}` : ''}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const PROV_LABELS: { p: Provenance; label: string; disabled?: boolean }[] = [
  { p: 'static', label: 'static' },
  { p: 'inferred', label: 'inferred' },
  { p: 'observed', label: 'observed', disabled: true },
];

function FilterBar({ g, filters, onFilters }: { g: GraphIndex; filters: Filters; onFilters(f: Filters): void }) {
  const languages = g.doc.project.languages;
  const dirs = useMemo(() => {
    const s = new Set<string>();
    for (const f of g.files) {
      const parts = (f.file ?? '').split('/');
      for (let i = 1; i < parts.length; i++) s.add(parts.slice(0, i).join('/') + '/');
    }
    return [...s].sort();
  }, [g]);

  const toggleLang = (lang: string) => {
    const cur = filters.languages ?? new Set(languages);
    const next = new Set(cur);
    if (next.has(lang)) next.delete(lang);
    else next.add(lang);
    onFilters({ ...filters, languages: next.size === languages.length ? null : next });
  };
  const toggleProv = (p: Provenance) => {
    const next = new Set(filters.provenance);
    if (next.has(p)) next.delete(p);
    else next.add(p);
    onFilters({ ...filters, provenance: next });
  };

  return (
    <div className="cm-filters" aria-label="Filters">
      <fieldset>
        <legend>Language</legend>
        {languages.map((l) => (
          <label key={l}>
            <input type="checkbox" checked={!filters.languages || filters.languages.has(l)} onChange={() => toggleLang(l)} />
            {l}
          </label>
        ))}
      </fieldset>
      <fieldset>
        <legend>Path</legend>
        <input
          className="cm-path-filter"
          list="cm-dirs"
          placeholder="dir/ or text"
          aria-label="Filter by file or directory"
          value={filters.path}
          onChange={(e) => onFilters({ ...filters, path: e.target.value })}
        />
        <datalist id="cm-dirs">{dirs.map((d) => <option key={d} value={d} />)}</datalist>
      </fieldset>
      <fieldset>
        <legend>Edges</legend>
        {PROV_LABELS.map(({ p, label, disabled }) => (
          <label key={p} className={`cm-prov-toggle cm-prov-${p}`} title={disabled ? 'Runtime edges arrive in a later phase' : ''}>
            <input type="checkbox" disabled={disabled} checked={filters.provenance.has(p)} onChange={() => toggleProv(p)} />
            {label}
          </label>
        ))}
      </fieldset>
    </div>
  );
}
