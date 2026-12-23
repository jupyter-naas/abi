'use client';

import { useMemo, useState } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { ChevronDown, ChevronRight, File as FileIcon, FilePlus, Folder, Trash2 } from 'lucide-react';
import { fileSize } from '@/i18n/format';
import { buildFileTree, type AppProjectFile, type FileTreeNode } from '@/lib/app-projects';
import { cn } from '@/lib/utils';

type Props = {
  files: AppProjectFile[];
  selected: string | null;
  dirtyPaths: Set<string>;
  entry: string | null;
  onSelect: (path: string) => void;
  onCreate: () => void;
  onDelete: (path: string) => void;
};

/** The app project's files (left column of the Apps editor). */
export function AppFileTree({ files, selected, dirtyPaths, entry, onSelect, onCreate, onDelete }: Props) {
  const t = useTranslations('apps.editor.files');
  const tc = useTranslations('common');
  const format = useFormatter();
  const tree = useMemo(() => buildFileTree(files), [files]);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());

  const toggle = (path: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  const render = (nodes: FileTreeNode[], depth: number) =>
    nodes.map((node) => {
      const pad = { paddingInlineStart: `${8 + depth * 12}px` };
      if (node.children) {
        const open = !collapsed.has(node.path);
        return (
          <div key={node.path}>
            <button
              type="button"
              onClick={() => toggle(node.path)}
              className="flex w-full items-center gap-1 py-1 pe-2 text-start text-xs text-muted-foreground hover:bg-muted/60"
              style={pad}
            >
              {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
              <Folder size={12} className="shrink-0" />
              <span dir="auto" className="truncate own-direction">{node.name}</span>
            </button>
            {open && render(node.children, depth + 1)}
          </div>
        );
      }
      const active = node.path === selected;
      return (
        <div
          key={node.path}
          className={cn(
            'group flex items-center gap-1 pe-1 text-xs',
            active ? 'bg-workspace-accent-10 text-foreground' : 'text-foreground/80 hover:bg-muted/60',
          )}
          style={pad}
        >
          <button
            type="button"
            onClick={() => onSelect(node.path)}
            title={`${node.path} · ${fileSize(format, node.size)}`}
            className="flex min-w-0 flex-1 items-center gap-1 py-1 text-start"
          >
            <FileIcon size={12} className="ms-3 shrink-0 text-muted-foreground" />
            <span className={cn('truncate', node.path === entry && 'font-semibold')}>{node.name}</span>
            {dirtyPaths.has(node.path) && (
              <span className="ms-1 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500" aria-label={t('unsaved')} />
            )}
          </button>
          <button
            type="button"
            onClick={() => onDelete(node.path)}
            title={t('delete', { path: node.path })}
            className="invisible rounded p-0.5 text-muted-foreground hover:text-red-600 group-hover:visible"
          >
            <Trash2 size={11} />
          </button>
        </div>
      );
    });

  return (
    <div className="flex h-full min-h-0 flex-col border-e border-border bg-background">
      <div className="flex items-center justify-between border-b border-border px-2 py-1.5">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
          {tc('files')}
        </span>
        <button
          type="button"
          onClick={onCreate}
          title={t('newFile')}
          className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          <FilePlus size={13} />
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto py-1">{render(tree, 0)}</div>
    </div>
  );
}
