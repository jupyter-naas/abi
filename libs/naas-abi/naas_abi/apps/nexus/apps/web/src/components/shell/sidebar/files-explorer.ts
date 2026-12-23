import type { FileInfo } from '@/stores/files';
import { filesScopeForSource } from '@/app/workspace/[workspaceId]/files/lib/drive-label';

/** Shared with the browse pane file list for internal drag-and-drop moves. */
export const NEXUS_FILE_DRAG_MIME = 'application/x-nexus-file';

/** Cache / expand key for one directory under a drive source. */
export function explorerDirKey(source: string, path: string): string {
  return `${source}::${normalizeExplorerPath(path)}`;
}

/** Strip leading/trailing slashes so root is always `''`. */
/**
 * Whether the tree must ask for a folder's listing: not when it is already listed or a
 * fetch for it is pending in the same load generation (the effects that open Files ask
 * for the same root at once); always when forced (refresh, after a move).
 */
export function explorerDirNeedsLoad({
  force = false,
  cached,
  inFlightGeneration,
  generation,
}: {
  force?: boolean;
  cached: boolean;
  inFlightGeneration: number | undefined;
  generation: number;
}): boolean {
  if (force) return true;
  if (cached) return false;
  return inFlightGeneration !== generation;
}

/**
 * What a run of the tree's workspace effect means: `mount` (first run, nothing cached),
 * `none` (effects re-ran for the same workspace, e.g. StrictMode), `switch` (another
 * workspace: drop the cache). Only `switch` may invalidate listings already asked for.
 */
export function explorerWorkspaceChange(
  previous: string | null | undefined,
  current: string | null,
): 'mount' | 'none' | 'switch' {
  if (previous === undefined) return 'mount';
  return previous === current ? 'none' : 'switch';
}

export function normalizeExplorerPath(path: string): string {
  return (path || '').replace(/^\/+|\/+$/g, '');
}

/** Parent directory of a path; root (`''`) has parent `''`. */
export function explorerParentPath(path: string): string {
  const normalized = normalizeExplorerPath(path);
  if (!normalized) return '';
  const idx = normalized.lastIndexOf('/');
  return idx < 0 ? '' : normalized.slice(0, idx);
}

/**
 * True when dropping `sourcePath` onto `targetFolderPath` is a real move.
 * Rejects self, current parent (no-op), and descendants (would nest under itself).
 */
export function canDropOntoExplorerFolder(
  sourcePath: string,
  targetFolderPath: string,
): boolean {
  const source = normalizeExplorerPath(sourcePath);
  const target = normalizeExplorerPath(targetFolderPath);
  if (!source) return false;
  if (source === target) return false;
  if (target.startsWith(`${source}/`)) return false;
  if (explorerParentPath(source) === target) return false;
  return true;
}

/**
 * Rewrite an open browse path after a folder move, or `null` if unaffected.
 * `docs/a` moved to `other/a` with browse at `docs/a/b` becomes `other/a/b`.
 */
export function explorerPathAfterMove(
  currentPath: string,
  oldPath: string,
  newPath: string,
): string | null {
  const current = normalizeExplorerPath(currentPath);
  const from = normalizeExplorerPath(oldPath);
  const to = normalizeExplorerPath(newPath);
  if (!from) return null;
  if (current === from) return to;
  if (current.startsWith(`${from}/`)) {
    return `${to}${current.slice(from.length)}`;
  }
  return null;
}

/**
 * True when `path` is `ancestor` or a descendant of it.
 * Used after rename/delete to decide if the open browse path is stale.
 */
export function explorerPathEqualsOrUnder(path: string, ancestor: string): boolean {
  const target = normalizeExplorerPath(path);
  const prefix = normalizeExplorerPath(ancestor);
  if (!prefix) return true;
  return target === prefix || target.startsWith(`${prefix}/`);
}

/**
 * Entry names for rename: non-empty after trim, no path separators, not `.` / `..`.
 */
export function isValidExplorerEntryName(name: string): boolean {
  const trimmed = name.trim();
  if (!trimmed) return false;
  if (trimmed === '.' || trimmed === '..') return false;
  if (trimmed.includes('/') || trimmed.includes('\\')) return false;
  return true;
}

/** Parent chain for auto-expanding to the open folder (root excluded). */
export function explorerAncestorPaths(path: string): string[] {
  const normalized = normalizeExplorerPath(path);
  if (!normalized) return [];
  const parts = normalized.split('/');
  const out: string[] = [];
  for (let i = 0; i < parts.length; i += 1) {
    out.push(parts.slice(0, i + 1).join('/'));
  }
  return out;
}

/**
 * Directories to expand so `currentPath` is visible under a drive.
 * Root listing is always `''` (API scopes empty path to the drive root).
 * Ancestors above `driveRoot` are skipped; the leaf itself is not expanded.
 */
export function explorerDirsToOpen(currentPath: string, driveRoot: string): string[] {
  const current = normalizeExplorerPath(currentPath);
  const root = normalizeExplorerPath(driveRoot);
  const dirs = [''];
  if (!current) return dirs;

  for (const ancestor of explorerAncestorPaths(current).slice(0, -1)) {
    if (root) {
      if (ancestor === root) continue;
      if (!ancestor.startsWith(`${root}/`)) continue;
    }
    dirs.push(ancestor);
  }
  return dirs;
}

/** Folders only, name-sorted (case-insensitive). */
export function explorerFolderEntries(files: FileInfo[]): FileInfo[] {
  return files
    .filter((file) => file.type === 'folder')
    .slice()
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
}

/** Folders then files, each group name-sorted (case-insensitive). */
export function explorerEntries(files: FileInfo[]): FileInfo[] {
  return files.slice().sort((a, b) => {
    if (a.type !== b.type) return a.type === 'folder' ? -1 : 1;
    return a.name.localeCompare(b.name, undefined, { sensitivity: 'base' });
  });
}

/**
 * True when `currentPath` is this folder (or the drive root when path is empty).
 * Compares normalized storage paths; also accepts a trailing-segment match when
 * the browse pane keeps a longer root prefix than the listed child path.
 */
export function isExplorerPathSelected(
  folderPath: string,
  currentPath: string,
  source: string,
  activeSource: string,
): boolean {
  if (source !== activeSource) return false;
  const folder = normalizeExplorerPath(folderPath);
  const current = normalizeExplorerPath(currentPath);
  if (folder === current) return true;
  if (!folder) return current === '';
  return current === folder || current.endsWith(`/${folder}`);
}

/** Query string for one directory listing (no pagination: one folder at a time). */
export function explorerListQuery(
  path: string,
  source: string,
  workspaceId: string | null,
): string {
  const scope = filesScopeForSource(source);
  const target = normalizeExplorerPath(path);
  const params = new URLSearchParams();
  params.set('path', target);
  // Only a view is listed: All Views is the views themselves.
  if (scope) params.set('scope', scope);
  if (scope !== 'my_drive' && workspaceId) {
    params.set('workspace_id', workspaceId);
  }
  return params.toString();
}

/** Case-insensitive substring match; empty query matches everything. */
export function matchesExplorerQuery(name: string, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return name.toLowerCase().includes(q);
}

/**
 * True when any already-loaded entry under `path` matches `query` by name.
 * Does not fetch; walks only entries present in `folderCache`.
 */
export function explorerLoadedSubtreeMatches(
  source: string,
  path: string,
  query: string,
  folderCache: Record<string, FileInfo[]>,
): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const cached = folderCache[explorerDirKey(source, path)];
  if (!cached) return false;
  for (const entry of explorerEntries(cached)) {
    if (entry.name.toLowerCase().includes(q)) return true;
    if (
      entry.type === 'folder'
      && explorerLoadedSubtreeMatches(
        source,
        normalizeExplorerPath(entry.path),
        query,
        folderCache,
      )
    ) {
      return true;
    }
  }
  return false;
}

/**
 * Keep folders and files whose name matches, or folders with a matching loaded descendant.
 * Empty / whitespace query returns entries unchanged (folders first, then files).
 */
export function filterExplorerEntriesByQuery(
  children: FileInfo[],
  query: string,
  source: string,
  folderCache: Record<string, FileInfo[]>,
): FileInfo[] {
  const entries = explorerEntries(children);
  const q = query.trim().toLowerCase();
  if (!q) return entries;
  return entries.filter((entry) => {
    if (entry.name.toLowerCase().includes(q)) return true;
    if (entry.type !== 'folder') return false;
    return explorerLoadedSubtreeMatches(
      source,
      normalizeExplorerPath(entry.path),
      query,
      folderCache,
    );
  });
}

/** Drive row stays visible when its label matches or loaded entries under it match. */
export function explorerDriveMatchesQuery(
  label: string,
  source: string,
  query: string,
  folderCache: Record<string, FileInfo[]>,
): boolean {
  if (matchesExplorerQuery(label, query)) return true;
  const q = query.trim();
  if (!q) return true;
  return explorerLoadedSubtreeMatches(source, '', query, folderCache);
}

/**
 * Where a row's ⋯ menu opens: below the trigger, or above when the status footer
 * (`h-7`, 28px) leaves no room, kept inside the viewport. It lines up with the
 * trigger's end: their right edges left to right, their left edges right to left. The
 * panel is portaled and fixed so the sidebar's overflow never clips it.
 */
export const EXPLORER_MENU_SIZE = { width: 160, height: 68 };
const EXPLORER_MENU_GAP_PX = 4;
export const EXPLORER_MENU_FOOTER_PX = 28;

export type ExplorerMenuPlacement = {
  top: number;
  left: number;
  placement: 'above' | 'below';
};

export function placeExplorerMenu(
  trigger: { top: number; left: number; right: number; bottom: number },
  viewport: { width: number; height: number },
  menu: { width: number; height: number } = EXPLORER_MENU_SIZE,
  rtl = false,
): ExplorerMenuPlacement {
  const gap = EXPLORER_MENU_GAP_PX;
  const usableBottom = viewport.height - EXPLORER_MENU_FOOTER_PX;
  const spaceBelow = usableBottom - trigger.bottom - gap;
  const spaceAbove = trigger.top - gap;
  const placement =
    spaceBelow >= menu.height || spaceBelow >= spaceAbove ? 'below' : 'above';

  let top =
    placement === 'above'
      ? trigger.top - gap - menu.height
      : trigger.bottom + gap;
  const maxTop = usableBottom - menu.height;
  top = Math.min(Math.max(0, top), Math.max(0, maxTop));

  let left = rtl ? trigger.left : trigger.right - menu.width;
  left = Math.min(
    Math.max(8, left),
    Math.max(8, viewport.width - menu.width - 8),
  );

  return { top, left, placement };
}

/** Recents: the files shown first, how many more each "See more" adds, the most there are. */
export const RECENTS_FIRST = 3;
export const RECENTS_STEP = 5;
export const RECENTS_MAX = 20;

/**
 * The query of the sidebar's Recents (`GET /api/files/recents`): the workspace's most
 * recently changed Workspace Files, from the object storage's log of writes, at most 20.
 */
export function recentFilesQuery(workspaceId: string): string {
  return new URLSearchParams({ workspace_id: workspaceId, limit: String(RECENTS_MAX) }).toString();
}

/**
 * What a failed Recents request means: no right to list Workspace Files (401, 403,
 * 404) hides the group; anything else (a server error, the network) is shown, with a
 * retry, rather than hiding the group until the next refresh.
 */
export function recentsFailure(status: number | null): 'closed' | 'error' {
  return status === 401 || status === 403 || status === 404 ? 'closed' : 'error';
}

/**
 * The Recents' controls: "See more" while some are hidden, "See less" (back to the first
 * three) once more show; none while a search looks through all of them.
 */
export function recentsControls(shown: number, total: number, filtering: boolean): { more: boolean; less: boolean } {
  if (filtering) return { more: false, less: false };
  return { more: shown < total, less: shown > RECENTS_FIRST && total > RECENTS_FIRST };
}

/** How many Recents a "See more" shows: five more, never past what there is (20 at most). */
export function nextRecentsCount(shown: number, total: number): number {
  return Math.min(shown + RECENTS_STEP, Math.max(Math.min(total, RECENTS_MAX), shown));
}
