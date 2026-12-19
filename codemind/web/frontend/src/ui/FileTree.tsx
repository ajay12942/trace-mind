import { useEffect, useMemo, useState } from 'react';

import { api, type FileEntry } from '../api';
import { useActions } from '../map/actions';
import { buildTree, graphFileCount, type TreeDir } from '../source/lines';

interface Props {
  /** Path of the file shown in the source panel, highlighted in the tree. */
  activePath: string | null;
  onClose(): void;
}

export function FileTree({ activePath, onClose }: Props) {
  const [files, setFiles] = useState<FileEntry[] | null>(null);
  const [truncated, setTruncated] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());

  useEffect(() => {
    api
      .files()
      .then((r) => {
        setFiles(r.files);
        setTruncated(r.truncated);
        // Large projects start with only the top level open.
        if (r.files.length > 80) {
          const dirs = new Set<string>();
          for (const f of r.files) {
            const parts = f.path.split('/');
            for (let i = 2; i < parts.length; i++) dirs.add(parts.slice(0, i).join('/') + '/');
          }
          setCollapsed(dirs);
        }
      })
      .catch((e) => setError(String(e?.message ?? e)));
  }, []);

  const tree = useMemo(() => (files ? buildTree(files) : null), [files]);

  // Keep the active file visible: open its directories.
  useEffect(() => {
    if (!activePath) return;
    setCollapsed((c) => {
      const parts = activePath.split('/');
      let changed = false;
      const next = new Set(c);
      for (let i = 1; i < parts.length; i++) {
        const d = parts.slice(0, i).join('/') + '/';
        if (next.delete(d)) changed = true;
      }
      return changed ? next : c;
    });
  }, [activePath]);

  const toggle = (path: string) =>
    setCollapsed((c) => {
      const next = new Set(c);
      if (!next.delete(path)) next.add(path);
      return next;
    });

  return (
    <nav className="cm-tree" data-testid="file-tree" aria-label="Project files">
      <div className="cm-tree-hd">
        <span>Files</span>
        {files && <span className="cm-muted">{files.length}</span>}
        <button className="cm-icon-btn" onClick={onClose} title="Hide the file tree" aria-label="Hide the file tree">
          «
        </button>
      </div>
      {error && <div className="cm-error">{error}</div>}
      {!tree && !error && <div className="cm-muted cm-pad">Loading…</div>}
      {tree && (
        <ul className="cm-tree-list" role="tree">
          <Dir dir={tree} depth={0} collapsed={collapsed} toggle={toggle} activePath={activePath} />
        </ul>
      )}
      {truncated && <div className="cm-muted cm-pad cm-small">List truncated: the project has more files than the panel shows.</div>}
    </nav>
  );
}

interface DirProps {
  dir: TreeDir;
  depth: number;
  collapsed: Set<string>;
  toggle(path: string): void;
  activePath: string | null;
}

function Dir({ dir, depth, collapsed, toggle, activePath }: DirProps) {
  const actions = useActions();
  const pad = (d: number) => ({ paddingLeft: 8 + d * 12 });
  return (
    <>
      {dir.dirs.map((d) => {
        const open = !collapsed.has(d.path);
        const n = graphFileCount(d);
        return (
          <li key={d.path} role="treeitem" aria-expanded={open}>
            <button className="cm-tree-row cm-tree-dir" style={pad(depth)} onClick={() => toggle(d.path)} title={d.path}>
              <span className="cm-caret">{open ? '▾' : '▸'}</span>
              {d.name}/
              {n > 0 && <span className="cm-tree-count" title="files in the graph">{n}</span>}
            </button>
            {open && (
              <ul role="group">
                <Dir dir={d} depth={depth + 1} collapsed={collapsed} toggle={toggle} activePath={activePath} />
              </ul>
            )}
          </li>
        );
      })}
      {dir.files.map((f) => {
        const name = f.path.slice(dir.path.length);
        const active = f.path === activePath;
        return (
          <li key={f.path} role="treeitem" aria-selected={active}>
            <button
              className={`cm-tree-row cm-tree-file${f.in_graph ? ' in-graph' : ''}${active ? ' is-active' : ''}`}
              style={pad(depth)}
              data-path={f.path}
              title={f.in_graph ? `${f.path} · in the graph (${f.language})` : `${f.path} · not in the graph`}
              onClick={() => (f.node_id ? actions.selectNode(f.node_id, { center: true }) : actions.openPath(f.path))}
            >
              <span className="cm-caret" />
              {name}
            </button>
          </li>
        );
      })}
    </>
  );
}
