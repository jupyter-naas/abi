'use client';

import { useEffect, useMemo } from 'react';
import type { Message } from '@/i18n/message';
import { create } from 'zustand';
import { authFetch } from '@/stores/auth';
import { useFilesStore } from '@/stores/files';
import {
  FEATURE_LIST_TTL_MS,
  defineWorkspaceList,
  peekList,
  prefetchList,
  readList,
} from '@/lib/feature-list-cache';
import { fileViewsPath, parseFileViews, type FileView } from '@/lib/file-views';
import { onResourceSessionChange, pathUnder, useResourceCache } from '@/lib/resource-cache';
import {
  ALL_VIEWS,
  isFileViewSource,
  offeredSource,
  viewFolders,
  type FileViewSource,
} from '@/app/workspace/[workspaceId]/files/lib/drive-label';

type Fetcher = (url: string) => Promise<Response>;

export type FileViewsStatus = 'loading' | 'ready' | 'error';

export interface FileViewsState {
  /** The workspace the views were asked from (`''` for none). */
  workspaceId: string;
  status: FileViewsStatus;
  views: FileView[];
  pending: { workspaceId: string; promise: Promise<void> } | null;
  load: (workspaceId: string, options?: { force?: boolean }) => Promise<void>;
}

/**
 * The views a workspace offers (`GET /api/files/views?workspace_id=`; `''`: none) on the
 * resource cache (`lib/feature-list-cache.ts`). They follow IAM: an IAM change drops every
 * kept answer, and a change of the views' own settings under `/api/files/views` drops them.
 */
export const FILE_VIEWS = defineWorkspaceList('file-views', FEATURE_LIST_TTL_MS.fileViews, (path) =>
  pathUnder(path, '/api/files/views'),
);

/** Warm the views (rail hover on Files: All Views is the views' folders). */
export function prefetchFileViews(workspaceId: string): void {
  prefetchList(FILE_VIEWS, { workspaceId }, () => authFetch(fileViewsPath(workspaceId || null)));
}

/**
 * The views of the file system the caller may open from a workspace
 * (`GET /api/files/views`), shared by the Files page and the sidebar: one request
 * per workspace at a time. The answer held shows at once and is read again once old
 * (`FILE_VIEWS`). A failed read keeps this workspace's last answer (the files API
 * decides each call anyway); with none, no view is listed.
 */
export function createFileViewsStore(fetcher: Fetcher = authFetch) {
  return create<FileViewsState>((set, get) => ({
    workspaceId: '',
    status: 'loading',
    views: [],
    pending: null,
    load: (workspaceId, options) => {
      const pending = get().pending;
      if (pending?.workspaceId === workspaceId) return pending.promise;
      const params = { workspaceId };
      const held = peekList(FILE_VIEWS, params, parseFileViews);
      const same = get().workspaceId === workspaceId;
      if (held) {
        set({ workspaceId, status: 'ready', views: held.data });
        if (held.fresh && !options?.force) return Promise.resolve();
      } else if (!options?.force && same && get().status === 'ready' && useResourceCache.getState().session === null) {
        // No confirmed session keeps nothing: the answer this store holds still counts.
        return Promise.resolve();
      } else {
        const known = same ? get().views : [];
        set({ workspaceId, status: known.length ? 'ready' : 'loading', views: known });
      }
      const call = { workspaceId, promise: Promise.resolve() };
      call.promise = (async () => {
        try {
          const response = await readList(FILE_VIEWS, params, () => fetcher(fileViewsPath(workspaceId || null)), {
            force: options?.force,
          });
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          const views = parseFileViews(await response.json());
          if (get().workspaceId === workspaceId) set({ status: 'ready', views });
        } catch {
          if (get().workspaceId === workspaceId) set({ status: 'error', views: get().views });
        } finally {
          if (get().pending === call) set({ pending: null });
        }
      })();
      set({ pending: call });
      return call.promise;
    },
  }));
}

export const useFileViewsStore = createFileViewsStore();

// Another identity: nothing of the previous one is listed.
onResourceSessionChange(() => useFileViewsStore.setState({ workspaceId: '', status: 'loading', views: [], pending: null }));

/** The views the caller may open from `workspaceId`, read when the workspace changes. */
export function useFileViews(workspaceId: string | null | undefined): {
  status: FileViewsStatus;
  views: FileView[];
} {
  const id = workspaceId ?? '';
  const known = useFileViewsStore((s) => s.workspaceId);
  const status = useFileViewsStore((s) => s.status);
  const views = useFileViewsStore((s) => s.views);
  const load = useFileViewsStore((s) => s.load);

  useEffect(() => {
    void load(id);
  }, [id, load]);

  if (known !== id) {
    // Before the effect runs: the views held for this workspace, if any, at once.
    const held = peekList(FILE_VIEWS, { workspaceId: id }, parseFileViews);
    return held ? { status: 'ready', views: held.data } : { status: 'loading', views: [] };
  }
  return { status, views };
}

/**
 * The views the Files page and sidebar offer from `workspaceId`, under the chosen
 * drive (`folders`: All Views' folders and the View dropdown's views). A view
 * open but not offered (another workspace's, a link's, a starred item's, the other
 * drive's) goes back to All Views once the views are known.
 */
export function useOfferedFileViews(workspaceId: string | null | undefined): {
  status: FileViewsStatus;
  views: FileView[];
  folders: { source: FileViewSource; label: Message }[];
} {
  const { status, views } = useFileViews(workspaceId);
  const activeDrive = useFilesStore((s) => s.activeDrive);
  const activeSource = useFilesStore((s) => s.activeSource);
  const chooseView = useFilesStore((s) => s.chooseView);
  const folders = useMemo(() => viewFolders(views, activeDrive), [views, activeDrive]);

  useEffect(() => {
    if (status !== 'ready' || !isFileViewSource(activeSource)) return;
    if (offeredSource(activeSource, folders) === ALL_VIEWS) chooseView(ALL_VIEWS);
  }, [activeSource, chooseView, folders, status]);

  return { status, views, folders };
}
