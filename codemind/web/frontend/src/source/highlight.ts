// Syntax highlighting is presentation only: it never feeds the graph, the map
// or any relationship. The grammar is picked from the file name (or the
// language the server reports), so no language is special-cased here.

import { escapeHtml, splitHighlighted } from './lines';

/** Files above these limits are shown as plain text to keep the panel fast. */
export const HIGHLIGHT_MAX_CHARS = 400_000;
export const HIGHLIGHT_MAX_LINES = 12_000;

type Hljs = typeof import('highlight.js').default;
let loader: Promise<Hljs> | null = null;

function loadHljs(): Promise<Hljs> {
  loader ??= import('highlight.js/lib/common').then((m) => m.default as Hljs);
  return loader;
}

/** Candidate grammar names for a file: its extension, its base name, then the reported language. */
export function grammarCandidates(path: string, language: string | null): string[] {
  const base = path.split('/').pop() ?? path;
  const dot = base.lastIndexOf('.');
  const out: string[] = [];
  if (dot > 0) out.push(base.slice(dot + 1).toLowerCase());
  out.push(base.toLowerCase());
  if (language) out.push(language.toLowerCase());
  return out;
}

export interface Highlighted {
  lines: string[]; // one balanced HTML string per source line
  grammar: string | null; // null = plain text
}

export function plain(lines: string[]): Highlighted {
  return { lines: lines.map(escapeHtml), grammar: null };
}

/** Highlight already-split lines; resolves to plain text when no grammar fits. */
export async function highlightLines(lines: string[], path: string, language: string | null): Promise<Highlighted> {
  const text = lines.join('\n');
  if (text.length > HIGHLIGHT_MAX_CHARS || lines.length > HIGHLIGHT_MAX_LINES) return plain(lines);
  let hljs: Hljs;
  try {
    hljs = await loadHljs();
  } catch {
    return plain(lines);
  }
  const grammar = grammarCandidates(path, language).find((c) => hljs.getLanguage(c));
  if (!grammar) return plain(lines);
  try {
    const html = hljs.highlight(text, { language: grammar, ignoreIllegals: true }).value;
    const out = splitHighlighted(html);
    // Never show misnumbered lines: fall back if the split disagrees.
    return out.length === lines.length ? { lines: out, grammar } : plain(lines);
  } catch {
    return plain(lines);
  }
}
