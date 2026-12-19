import { memo, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { api, ApiError, type SourceText } from '../api';
import { highlightLines, plain, type Highlighted } from './highlight';
import { splitLines, type GutterMark } from './lines';

export type { GutterMark };

/** One fetch per file per session: the workspace is a read-only snapshot. */
const cache = new Map<string, Promise<SourceText>>();
function fetchSource(path: string): Promise<SourceText> {
  let p = cache.get(path);
  if (!p) {
    p = api.source(path);
    p.catch(() => cache.delete(path)); // let a later attempt retry
    cache.set(path, p);
  }
  return p;
}

export interface ScrollTarget {
  line: number;
  mode: 'start' | 'center' | 'nearest';
  nonce: number;
}

interface Props {
  path: string;
  /** Inclusive line range of the selected node, highlighted. */
  range?: [number, number] | null;
  /** A single marked line (call site or clicked line). */
  mark?: number | null;
  scrollTo?: ScrollTarget | null;
  gutter?: Map<number, GutterMark>;
  onLineClick?(line: number): void;
}

interface Loaded {
  path: string;
  src: SourceText;
  hl: Highlighted;
}

export function SourceView({ path, range, mark, scrollTo, gutter, onLineClick }: Props) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let live = true;
    setError(null);
    fetchSource(path)
      .then((src) => {
        if (!live) return;
        const lines = splitLines(src.text);
        setLoaded({ path, src, hl: plain(lines) });
        return highlightLines(lines, path, src.language).then((hl) => {
          if (live && hl.grammar) setLoaded({ path, src, hl });
        });
      })
      .catch((e) => {
        if (!live) return;
        setLoaded(null);
        setError(e instanceof ApiError ? `${e.message} (${e.status})` : String(e?.message ?? e));
      });
    return () => {
      live = false;
    };
  }, [path]);

  const ready = loaded?.path === path;

  // Bring the target line into view once the file is rendered.
  useLayoutEffect(() => {
    const el = box.current;
    if (!ready || !el) return;
    if (!scrollTo) {
      el.scrollTop = 0;
      return;
    }
    const row = el.querySelector<HTMLElement>(`[data-line="${scrollTo.line}"]`);
    if (!row) return;
    const top = row.offsetTop;
    const visible = top >= el.scrollTop && top + row.offsetHeight <= el.scrollTop + el.clientHeight;
    if (scrollTo.mode === 'nearest' && visible) return;
    el.scrollTop = Math.max(0, top - el.clientHeight * (scrollTo.mode === 'start' ? 0.18 : 0.42));
  }, [ready, path, scrollTo?.line, scrollTo?.mode, scrollTo?.nonce]); // eslint-disable-line react-hooks/exhaustive-deps

  if (error)
    return (
      <div className="cm-source cm-source-error" data-testid="source-view" data-path={path}>
        <div className="cm-error">Cannot show {path}: {error}</div>
      </div>
    );
  if (!ready) return <div className="cm-source cm-muted cm-pad" data-testid="source-view" data-state="loading">Loading source…</div>;

  const { src, hl } = loaded!;
  const [r0, r1] = range ?? [0, -1];
  return (
    <div className="cm-source" data-testid="source-view" data-path={path} data-state="ready" data-grammar={hl.grammar ?? 'plain'}>
      <div className="cm-source-hd">
        <span className="cm-source-path">{src.path}</span>
        <span className="cm-muted">
          {src.total_lines} line{src.total_lines === 1 ? '' : 's'}
          {hl.grammar ? '' : ' · plain text'}
        </span>
      </div>
      <div className="cm-code" ref={box} role="list" aria-label={`Source of ${src.path}`}>
        {hl.lines.map((html, i) => {
          const n = i + 1;
          return (
            <Row
              key={n}
              n={n}
              html={html}
              inRange={n >= r0 && n <= r1}
              edge={n === r0 ? 'start' : n === r1 ? 'end' : undefined}
              marked={n === mark}
              gut={gutter?.get(n)}
              onClick={onLineClick}
            />
          );
        })}
      </div>
    </div>
  );
}

interface RowProps {
  n: number;
  html: string;
  inRange: boolean;
  edge?: 'start' | 'end';
  marked: boolean;
  gut?: GutterMark;
  onClick?(line: number): void;
}

const Row = memo(function Row({ n, html, inRange, edge, marked, gut, onClick }: RowProps) {
  const cls = ['cm-row', inRange && 'is-range', edge && `is-range-${edge}`, marked && 'is-marked'].filter(Boolean).join(' ');
  return (
    <div className={cls} data-line={n} role="listitem" onClick={onClick ? () => onClick(n) : undefined}>
      <span className="cm-ln">{n}</span>
      <span className={`cm-gut${gut ? ` cm-gut-${gut.provenance}` : ''}`} title={gut?.title}>
        {gut ? (gut.provenance === 'static' ? '●' : '◌') : ''}
      </span>
      {/* highlight.js output: the source text is HTML-escaped by the highlighter (or escapeHtml). */}
      <code className="cm-src" dangerouslySetInnerHTML={{ __html: html || ' ' }} />
    </div>
  );
});
