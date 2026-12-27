'use client';

import React, { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { ChevronRight, Clock, File } from 'lucide-react';
import { cn } from '@/lib/utils';
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import type { FileInfo } from '@/stores/files';
import { shellTokens } from '../tokens';
import {
  RECENTS_FIRST,
  RECENTS_MAX,
  matchesExplorerQuery,
  nextRecentsCount,
  recentFilesQuery,
  recentsControls,
  recentsFailure,
} from './files-explorer';

/**
 * Recents, under Starred: the workspace's most recently changed files (Workspace
 * Files, any folder, from the object storage's log of writes), 20 at most, fetched
 * once: three shown first, five more per "See more", "See less" back to three. Hidden when the caller may not
 * list Workspace Files. `refreshKey` changes reload it (File → Refresh).
 * The parent keys it by workspace: another workspace starts afresh (three, nothing
 * of the previous one shown).
 */
export function FilesRecents({
  workspaceId,
  query,
  refreshKey,
  rowClassName,
  iconSize,
  onOpen,
}: {
  workspaceId: string | null;
  query: string;
  refreshKey: number;
  rowClassName: string;
  iconSize: number;
  onOpen: (file: FileInfo) => void;
}) {
  const t = useTranslations('shell.sidebar.files.recents');
  const tc = useTranslations('common');
  const [expanded, setExpanded] = useState(true);
  const [shown, setShown] = useState(RECENTS_FIRST);
  const [files, setFiles] = useState<FileInfo[]>([]);
  const [status, setStatus] = useState<'loading' | 'ready' | 'closed' | 'error'>('loading');
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    if (!workspaceId) {
      setStatus('closed');
      return;
    }
    let cancelled = false;
    // A refresh keeps the rows shown until the reply.
    setStatus((previous) => (previous === 'ready' ? previous : 'loading'));
    (async () => {
      try {
        const response = await authFetch(
          `${getApiUrl()}/api/files/recents?${recentFilesQuery(workspaceId)}`,
        );
        if (cancelled) return;
        if (!response.ok) {
          setStatus(recentsFailure(response.status));
          return;
        }
        const data = (await response.json()) as { files?: FileInfo[] };
        if (cancelled) return;
        const listed = Array.isArray(data.files) ? data.files : [];
        setFiles(listed.filter((file) => file.type === 'file').slice(0, RECENTS_MAX));
        setStatus('ready');
      } catch {
        if (!cancelled) setStatus(recentsFailure(null));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [workspaceId, refreshKey, retry]);

  if (status === 'closed') return null;

  const filtering = query.trim().length > 0;
  // A search looks through all of them; otherwise the first `shown`.
  const visible = filtering
    ? files.filter((file) => matchesExplorerQuery(file.name, query))
    : files.slice(0, shown);
  const { more, less } = recentsControls(shown, files.length, filtering);

  return (
    <div className="mb-2 space-y-0.5 border-b border-border/50 pb-2" data-testid="files-explorer-recents">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded((value) => !value)}
        className={cn(
          'flex w-full items-center gap-1 rounded-md px-1 py-1 hover:text-foreground',
          shellTokens.sidebar.sectionLabel,
        )}
      >
        <ChevronRight size={12} className={cn('transition-transform', expanded && 'rotate-90')} />
        <Clock size={11} className="text-muted-foreground" />
        <span className="flex-1 truncate text-start">{t('title')}</span>
      </button>
      {expanded && (
        <div className="ms-3 space-y-0.5">
          {status === 'error' ? (
            <p className="flex items-center gap-1 px-2 py-1 text-caption text-muted-foreground" role="alert">
              <span className="flex-1">{t('loadFailed')}</span>
              <button
                type="button"
                onClick={() => {
                  setStatus('loading');
                  setRetry((value) => value + 1);
                }}
                className="rounded px-1 hover:bg-workspace-accent-10 hover:text-foreground"
              >
                {tc('retry')}
              </button>
            </p>
          ) : status === 'loading' && files.length === 0 ? (
            <p className="px-2 py-1 text-caption text-muted-foreground" role="status">
              {tc('loading')}
            </p>
          ) : files.length === 0 ? (
            <p className="px-2 py-1 text-caption text-muted-foreground">{t('empty')}</p>
          ) : visible.length === 0 ? (
            <p className="px-2 py-1 text-caption text-muted-foreground">{t('noMatches')}</p>
          ) : (
            visible.map((file) => (
              <div key={file.path} data-ontology-tree-row className="flex items-center gap-0.5">
                <button
                  type="button"
                  data-ontology-tree-item={`recent:${file.path}`}
                  data-ontology-tree-select
                  data-testid="files-explorer-recent"
                  onClick={() => onOpen(file)}
                  className={cn(
                    'flex flex-1 items-center gap-1 rounded-md text-start transition-colors',
                    rowClassName,
                    'hover:bg-workspace-accent-10',
                  )}
                  title={file.path.split('/').slice(3).join('/') || file.name}
                >
                  <File size={iconSize} className="flex-shrink-0 text-muted-foreground" />
                  <span dir="auto" className="flex-1 truncate own-direction">{file.name}</span>
                </button>
              </div>
            ))
          )}
          {(more || less) && (
            <div className="flex items-center gap-0.5">
              {more && (
                <button
                  type="button"
                  data-testid="files-explorer-recents-more"
                  onClick={() => setShown((value) => nextRecentsCount(value, files.length))}
                  className="rounded-md px-2 py-1 text-start text-caption text-muted-foreground hover:bg-workspace-accent-10 hover:text-foreground"
                >
                  {t('seeMore')}
                </button>
              )}
              {less && (
                <button
                  type="button"
                  data-testid="files-explorer-recents-less"
                  onClick={() => setShown(RECENTS_FIRST)}
                  className="rounded-md px-2 py-1 text-start text-caption text-muted-foreground hover:bg-workspace-accent-10 hover:text-foreground"
                >
                  {t('seeLess')}
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
