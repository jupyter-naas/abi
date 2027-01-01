'use client';

import { useFormatter, useTranslations } from 'next-intl';
import { msg, useText, UserError } from '@/i18n/message';
import { mediumDate } from '@/i18n/format';
import { useEffect, useState, useRef, useCallback, useMemo } from 'react';
import { useRouter, useParams, usePathname, useSearchParams } from 'next/navigation';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { linkedImages, MarkdownImage } from '@/components/markdown/markdown-image';
import { Header } from '@/components/shell/header';
import { 
  FileCode, 
  FileCode2,
  FileText,
  FileJson,
  FileImage,
  FileSpreadsheet,
  FileArchive,
  FileVideo,
  FileAudio,
  Presentation,
  Folder, 
  FolderPlus, 
  RefreshCw, 
  Upload, 
  Download, 
  Trash2,
  MoreVertical,
  PackageOpen,
  Archive,
  Search,
  Eye,
  Code,
  Star,
  X,
  ArrowLeft,
  ArrowUp,
  ArrowDown,
  Info,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { useIsMobile } from '@/hooks/use-is-mobile';
import {
  useFilesStore,
  type FileInfo,
  type FileSortKey,
  type SortDirection,
} from '@/stores/files';
import { authFetch, useAuthStore, LONG_READ_TIMEOUT_MS } from '@/stores/auth';
import { useWorkspaceStore } from '@/stores/workspace';
import { usePrompt, useConfirm } from '@/components/ui/dialogs';
import { PdfViewer } from '@/components/files/pdf-viewer';
import { CsvPreview } from '@/components/files/csv-preview';
import { FilesAddSheet } from '../components/files-add-sheet';
import { FilesMenuBar } from '../components/files-menu-bar';
import { requestFilesExplorerRefresh } from '../lib/explorer-refresh';
import { canPrepareInBackground, downloadBlob, formatDownloadBytes } from '../lib/download-errors';
import { PrepareArchiveDialog } from '../components/prepare-archive-dialog';
import { MyDownloadsDialog } from '../components/my-downloads-dialog';
import { FolderDetailsDialog } from '../components/folder-details-dialog';
import { FolderSizeLabel } from '../components/folder-size';
import {
  createFolderStatsBatcher,
  invalidateFolderStats,
  folderStatsCache,
  type StatsContext,
} from '../lib/folder-stats';
import { viewFlagActive } from '@/lib/view-flag';
import { dismissToast, toast } from '@/components/ui/toast';
import { carriesExternalFiles, leavesDropZone } from '../lib/drop-zone';
import { listOnSourceChange, startNavigation, type PendingNavigation } from '../lib/files-navigation';
import { createFilesUrlSync, expectFilesUrl, filesUrlWrite, takeFilesUrl } from '../lib/files-url-sync';
import { routerNavigationPending } from '@/lib/router-navigation';
import { isSystemPath, withoutSystemFiles } from '@/lib/system-files';
import { FilesMobileRow } from '../components/files-mobile-row';
import { FilesMobileToolbar } from '../components/files-mobile-toolbar';
import '../components/files-components.css';
import {
  ALL_VIEWS,
  driveRootForSource,
  filesScopeForSource,
  isFileViewSource,
  relativeDrivePath,
  viewLabel,
} from '../lib/drive-label';
import { DRIVE_SETTINGS_PATH, driveSettingsShown } from '../lib/drive-settings';
import { FilesViewsRoot } from '../components/files-views-root';
import { useFileViewsStore, useOfferedFileViews } from '@/hooks/use-file-views';
import { usePlatformSettingsAccess } from '@/hooks/use-platform-settings-access';
import {
  matchListedFile,
  filesNavigationFromUrl,
  filesUrlSearch,
} from '../lib/files-route';
import {
  ontologySpacing,
  ontologySpacingRoute,
  type OntologySpacingValue,
} from '@/lib/ontology-spacing';
import { usePublishFeatureResource } from '@/stores/feature-pane';
import { PrivateToPerson, usePrivateTo } from '@/components/view-as/private-to-person';
import './browse.css';

type FileWithRelativeDir = { file: File; relativeDir?: string };

async function readDirectoryEntries(
  reader: FileSystemDirectoryReader,
): Promise<FileSystemEntry[]> {
  const all: FileSystemEntry[] = [];
  while (true) {
    const batch: FileSystemEntry[] = await new Promise((resolve, reject) => {
      reader.readEntries(resolve, reject);
    });
    if (batch.length === 0) break;
    all.push(...batch);
  }
  return all;
}

async function collectEntries(
  entries: FileSystemEntry[],
  parentDir = '',
): Promise<FileWithRelativeDir[]> {
  const out: FileWithRelativeDir[] = [];
  for (const entry of entries) {
    if (entry.isFile) {
      const fileEntry = entry as FileSystemFileEntry;
      const file = await new Promise<File>((resolve, reject) => {
        fileEntry.file(resolve, reject);
      });
      out.push({ file, relativeDir: parentDir || undefined });
    } else if (entry.isDirectory) {
      const dirEntry = entry as FileSystemDirectoryEntry;
      const children = await readDirectoryEntries(dirEntry.createReader());
      const childDir = parentDir ? `${parentDir}/${entry.name}` : entry.name;
      const nested = await collectEntries(children, childDir);
      out.push(...nested);
    }
  }
  return out;
}

const SYSTEM_FILES_READ_ONLY = msg('files.browse.systemReadOnly');

/** My Files is the person's own: in a view it is private, and nothing is asked for. */
/**
 * The Files URL the page last applied or wrote, and the URL a navigation that pushes its own
 * (tree, starred item, search, Home) waits for, for this page load (`files-url-sync`).
 */
const filesUrl = createFilesUrlSync();

const currentFilesSearch = (): string => window.location.search.replace(/^\?/, '');

export default function FilesPage() {
  const activeSource = useFilesStore((s) => s.activeSource);
  const privateTo = usePrivateTo();
  if (privateTo && activeSource === 'my-files') return <PrivateMyFiles />;
  return <FilesBrowser />;
}

/** My Files, private to the person the view is of. */
function PrivateMyFiles() {
  const text = useText();
  return <PrivateToPerson what={text(viewLabel('my-files'))} />;
}

function FilesBrowser() {
  const router = useRouter();
  const params = useParams();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const workspaceId = params.workspaceId as string;
  // The files store's error is a message of the catalog or the API's text (#2138).
  const text = useText();
  const t = useTranslations('files.browse');
  const tc = useTranslations('common');
  const format = useFormatter();
  const spacing = ontologySpacing(searchParams?.toString() || '', 'comfortable');
  const setSpacing = useCallback(
    (value: OntologySpacingValue) => {
      const next = ontologySpacingRoute(searchParams?.toString() || '', value);
      const query = next.toString();
      router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    },
    [pathname, router, searchParams],
  );
  
  const {
    files,
    loading,
    error,
    currentPath,
    filesTotal,
    filesSortBy,
    filesSortDir,
    setFilesSort,
    showSystemFiles,
    setShowSystemFiles,
    fetchFiles,
    createFile,
    createFolder,
    deleteFile,
    renameFile,
    uploadFile,
    uploadFiles,
    refreshFiles,
    openFile,
    activeSource,
    listedSource,
    setActiveSource,
    restoreFilesState,
    viewChoice,
    activeDrive,
    setError,
    uploadProgress,
    starredItems,
    starItem,
    unstarItem,
    starredNavigation,
    setStarredNavigation,
  } = useFilesStore();
  const activeFile = useFilesStore((s) => s.activeFile);

  // The open file (else folder) rides into the right chat pane so the Files
  // agent's tools default to it. Only the views its tools can reach.
  const paneDrive =
    activeSource === 'my-files' ? 'my_drive:' : activeSource === 'workspace-files' ? '' : null;
  usePublishFeatureResource(
    paneDrive === null
      ? null
      : activeFile
        ? { feature: 'files', kind: 'file', id: `${paneDrive}${activeFile}`, label: activeFile.split('/').pop() }
        : { feature: 'files', kind: 'folder', id: `${paneDrive}${currentPath}`, label: currentPath || 'root' },
  );

  const { prompt, dialog: promptDialog } = usePrompt();
  const { confirm, dialog: confirmDialog } = useConfirm();
  const isMobile = useIsMobile();

  const [viewMode, setViewMode] = useState<'list' | 'grid'>('list');
  // Folders whose archive is being prepared for download.
  const [preparingDownloads, setPreparingDownloads] = useState<Set<string>>(() => new Set());
  // A folder whose archive is prepared in the background (S2), and File › My downloads.
  const [archiveFolder, setArchiveFolder] = useState<FileInfo | null>(null);
  const [myDownloadsOpen, setMyDownloadsOpen] = useState(false);
  // A folder's details: its size and file count (#1786 S3).
  const [detailsFolder, setDetailsFolder] = useState<FileInfo | null>(null);
  const [searchQuery, setSearchQuery] = useState('');
  // Debounced search term used to drive the server-side search fetch, so we
  // don't hit the API on every keystroke.
  const [debouncedSearch, setDebouncedSearch] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(searchQuery.trim()), 300);
    return () => clearTimeout(timer);
  }, [searchQuery]);
  // Client-side pagination: cap how many rows render at once so large folders
  // (e.g. 200+ files) don't freeze the page while the API returns everything.
  const PAGE_SIZE_OPTIONS = [10, 20, 50] as const;
  const [pageSize, setPageSize] = useState<number>(50);
  const [currentPage, setCurrentPage] = useState(1);
  // Latest page size, readable from effects without making them re-run/re-fetch.
  const pageSizeRef = useRef(pageSize);
  useEffect(() => {
    pageSizeRef.current = pageSize;
  }, [pageSize]);
  // The search term of the last fetch we issued. Updated synchronously so the
  // debounced-search effect can tell a user edit apart from a fetch that
  // navigation/mount already performed, avoiding a duplicate round-trip.
  const lastSearchRef = useRef('');
  const [selectedFiles, setSelectedFiles] = useState<string[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  const [dropTargetPath, setDropTargetPath] = useState<string | null>(null);
  const [activeContextMenu, setActiveContextMenu] = useState<string | null>(null);
  const [addSheetOpen, setAddSheetOpen] = useState(false);
  const [toolbarMenuOpen, setToolbarMenuOpen] = useState(false);
  const [pdfViewerFileName, setPdfViewerFileName] = useState<string | null>(null);
  const [pdfViewerUrl, setPdfViewerUrl] = useState<string | null>(null);
  const [pdfViewerLoading, setPdfViewerLoading] = useState(false);
  const [pdfViewerError, setPdfViewerError] = useState<string | null>(null);
  const [pdfViewerDownloadFile, setPdfViewerDownloadFile] = useState<FileInfo | null>(null);
  const [imageViewerFileName, setImageViewerFileName] = useState<string | null>(null);
  const [imageViewerUrl, setImageViewerUrl] = useState<string | null>(null);
  const [imageViewerLoading, setImageViewerLoading] = useState(false);
  const [imageViewerError, setImageViewerError] = useState<string | null>(null);
  const [textViewerFileName, setTextViewerFileName] = useState<string | null>(null);
  const [textViewerContent, setTextViewerContent] = useState<string>('');
  const [textViewerMode, setTextViewerMode] = useState<'markdown' | 'csv' | 'code'>('code');
  // HTML files get a rendered preview with a toggle between preview and source.
  const [textViewerIsHtml, setTextViewerIsHtml] = useState(false);
  const [htmlPreview, setHtmlPreview] = useState(true);
  const [textViewerLoading, setTextViewerLoading] = useState(false);
  const [textViewerError, setTextViewerError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  // When a starred navigation is pending, skip the regular fetch triggered by activeSource change
  // A folder a navigation (tree, starred item, deep link) still has to list, in its view.
  const pendingNavRef = useRef<PendingNavigation | null>(null);
  // Local path of the file to auto-preview once files finish loading
  const [localPendingPreview, setLocalPendingPreview] = useState<string | null>(null);

  // Close context menu when clicking outside
  useEffect(() => {
    const handleClickOutside = () => {
      setActiveContextMenu(null);
      setToolbarMenuOpen(false);
    };
    if (activeContextMenu || toolbarMenuOpen) {
      document.addEventListener('click', handleClickOutside);
      return () => document.removeEventListener('click', handleClickOutside);
    }
  }, [activeContextMenu, toolbarMenuOpen]);

  useEffect(() => {
    return () => {
      if (pdfViewerUrl) {
        URL.revokeObjectURL(pdfViewerUrl);
      }
    };
  }, [pdfViewerUrl]);

  const clearImageViewerState = () => {
    setImageViewerFileName(null);
    setImageViewerError(null);
    setImageViewerLoading(false);
    setImageViewerUrl((url) => {
      if (url) URL.revokeObjectURL(url);
      return null;
    });
  };

  const clearTextViewerState = () => {
    setTextViewerFileName(null);
    setTextViewerContent('');
    setTextViewerError(null);
    setTextViewerLoading(false);
    setTextViewerIsHtml(false);
    setHtmlPreview(true);
  };

  const clearPdfViewerState = () => {
    setPdfViewerFileName(null);
    setPdfViewerError(null);
    setPdfViewerDownloadFile(null);
    setPdfViewerLoading(false);
    setPdfViewerUrl((url) => {
      if (url) URL.revokeObjectURL(url);
      return null;
    });
  };

  const isPreviewOpen = !!(pdfViewerFileName || imageViewerFileName || textViewerFileName);
  const previewFileName = pdfViewerFileName || imageViewerFileName || textViewerFileName;

  // Close any open preview viewer when the user presses Escape.
  useEffect(() => {
    if (!isPreviewOpen) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      clearPdfViewerState();
      clearImageViewerState();
      clearTextViewerState();
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [isPreviewOpen]);

  useEffect(() => {
    return () => {
      if (imageViewerUrl) {
        URL.revokeObjectURL(imageViewerUrl);
      }
    };
  }, [imageViewerUrl]);

  // Handle navigation triggered by a sidebar tree folder or a starred item. Its folder is
  // listed now (same view) or by the source-change effect once its view is rendered
  // (`startNavigation`), never left to a flag a later view change would consume.
  useEffect(() => {
    if (!starredNavigation) return;
    // The navigation opens its folder; the URL its caller pushes is taken as applied once it lands.
    expectFilesUrl(filesUrl, starredNavigation.url, currentFilesSearch());
    clearPdfViewerState();
    clearImageViewerState();
    clearTextViewerState();
    const before = useFilesStore.getState().activeSource;
    setActiveSource(starredNavigation.source);
    const nav = startNavigation(before, useFilesStore.getState().activeSource, starredNavigation.path);
    pendingNavRef.current = nav.pending;
    setSearchQuery('');
    setDebouncedSearch('');
    lastSearchRef.current = '';
    setCurrentPage(1);
    if (nav.listNow !== null) {
      fetchFiles(nav.listNow, {
        limit: pageSizeRef.current,
        offset: 0,
        search: '',
        workspaceId,
      });
    }
    if (starredNavigation.previewPath) {
      setLocalPendingPreview(starredNavigation.previewPath);
    }
    setStarredNavigation(null);
  }, [starredNavigation, setActiveSource, fetchFiles, setStarredNavigation, workspaceId]);

  // The URL opens what it names (`filesNavigationFromUrl`): a page load, a link, browser
  // Back/Forward inside Files. A bare /files opens "All Views / Workspace Files"; an old
  // ?source=&path= link opens the view it became. A URL already applied or written in this
  // page load (Back from another page, a remount), the URL a navigation pushed, or one whose
  // change is not the Files keys (`spacing`) is not applied (`takeFilesUrl`). While a router
  // navigation is in flight, its URL is taken once it lands. Storage keys are not HTTP routes;
  // stay inside the Files UI.
  useEffect(() => {
    if (starredNavigation) return;
    if (routerNavigationPending()) return;
    const search = currentFilesSearch();
    if (!takeFilesUrl(filesUrl, search)) return;
    const { state: urlState, folderPath, previewPath } = filesNavigationFromUrl(search);
    clearPdfViewerState();
    clearImageViewerState();
    clearTextViewerState();
    const before = useFilesStore.getState().activeSource;
    restoreFilesState(urlState);
    const nav = startNavigation(before, useFilesStore.getState().activeSource, folderPath);
    pendingNavRef.current = nav.pending;
    setSearchQuery('');
    setDebouncedSearch('');
    lastSearchRef.current = '';
    setCurrentPage(1);
    if (nav.listNow !== null) {
      fetchFiles(nav.listNow, {
        limit: pageSizeRef.current,
        offset: 0,
        search: '',
        workspaceId,
      });
    }
    if (previewPath) setLocalPendingPreview(previewPath);
  }, [searchParams, starredNavigation, restoreFilesState, fetchFiles, workspaceId]);

  // The URL keeps the page's state (drive, View picker, open view, folder), so a reload, a
  // shared link or Back opens the same place. Only a settled state is written: the listing
  // shown belongs to the open view (`listedSource`), nothing loads, no error, no navigation
  // waiting for its view (`listedSource` is a dependency: All Views lists nothing, so only
  // it changes there). Nothing is written while a router navigation is in flight: Next would
  // drop it (`filesUrlWrite`); its landing re-runs this. `replaceState(null, …)` keeps Next's
  // search params in sync; other parameters (`spacing`) are kept, a stale `preview` dropped.
  useEffect(() => {
    if (pendingNavRef.current && !pendingNavRef.current.listed) return;
    const state = useFilesStore.getState();
    if (state.loading || state.error || state.listedSource !== state.activeSource) return;
    const search = filesUrlSearch(window.location.search, {
      drive: state.activeDrive,
      view: state.viewChoice,
      source: state.activeSource,
      path: state.currentPath,
    });
    if (!filesUrlWrite(filesUrl, search, window.location.search, routerNavigationPending())) return;
    window.history.replaceState(null, '', `${window.location.pathname}${search}`);
  }, [activeDrive, viewChoice, activeSource, currentPath, listedSource, loading, error, searchParams]);

  // Once the files list loads, open the pending preview (if any).
  useEffect(() => {
    if (!localPendingPreview || loading) return;
    const target = matchListedFile(files, localPendingPreview);
    if (!target) return;
    setLocalPendingPreview(null);
    if (isPdfFile(target)) openPdfViewer(target);
    else if (isOfficeFile(target)) openOfficePreview(target);
    else if (isImageFile(target)) openImageViewer(target);
    else if (isTextFile(target)) openTextViewer(target);
  // isPdfFile etc. are stable inline functions — listing them would cause an infinite loop
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [localPendingPreview, files, loading]);
  
  // All Views: one folder per view the caller may open; nothing is listed from the API.
  const isViewsRoot = activeSource === ALL_VIEWS;
  const filesScope = filesScopeForSource(activeSource);
  const fileQueryParams = `workspace_id=${encodeURIComponent(workspaceId)}&scope=${filesScope ?? ''}`;
  // Folder sizes (#1786 S3): the rows of the open folder ask through one batcher per
  // view (20 folders a call, one call at a time); a new folder or view starts afresh.
  const statsContext = useMemo<StatsContext | null>(
    () => (filesScope ? { scope: filesScope, workspaceId } : null),
    [filesScope, workspaceId],
  );
  const statsBatcher = useMemo(
    () => (statsContext ? createFolderStatsBatcher({ context: statsContext, cache: folderStatsCache }) : null),
    // A batcher per open folder: leaving it drops what it had not asked yet.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [statsContext, currentPath],
  );
  useEffect(() => () => statsBatcher?.dispose(), [statsBatcher]);
  const {
    status: viewsStatus,
    folders: allowedViewFolders,
  } = useOfferedFileViews(workspaceId);
  // "Drive settings…" opens Platform settings › Drives: shown to who may open it.
  const { actions: platformActions } = usePlatformSettingsAccess();
  const showDriveSettings = driveSettingsShown(platformActions);
  // All Views' search filters its folders by name (a view lists from the API).
  const shownViewFolders = allowedViewFolders
    .map((folder) => ({ source: folder.source, label: text(folder.label) }))
    .filter((folder) => folder.label.toLowerCase().includes(searchQuery.trim().toLowerCase()));

  const authUserId = useAuthStore((state) => state.user?.id);
  const workspaceRow = useWorkspaceStore((state) =>
    state.workspaces.find((w) => w.id === workspaceId),
  );
  const driveRoot = driveRootForSource(
    activeSource,
    workspaceId,
    authUserId,
    workspaceRow?.organizationId,
  );
  const driveLabel = text(viewLabel(activeSource));
  // Under All Views, an open view's breadcrumb starts at All Views.
  const showAllViewsCrumb = viewChoice === ALL_VIEWS && !isViewsRoot;
  const relativePath = relativeDrivePath(currentPath, driveRoot, activeSource, workspaceId);

  const sourceRunRef = useRef<string | null>(null);
  useEffect(() => {
    if (!workspaceId) return;
    // Once per (workspace, view): StrictMode's second mount run, or a run for another
    // dependency, must not list again (it would replace a navigation's folder with the root).
    const runKey = `${workspaceId}::${activeSource}`;
    if (sourceRunRef.current === runKey) return;
    const mountRun = sourceRunRef.current === null;
    sourceRunRef.current = runKey;
    // A pending navigation lists its folder once its view is the rendered one; a render
    // behind the store waits; otherwise the open view's root, or on mount the folder the
    // store already shows for it (Back from another page, a remount).
    const store = useFilesStore.getState();
    const next = listOnSourceChange(
      pendingNavRef.current,
      activeSource,
      store.activeSource,
      mountRun && store.listedSource === activeSource ? store.currentPath : '',
    );
    pendingNavRef.current = next.pending;
    if (next.list === null) return;

    // Clear any previous errors
    setError(null);

    // Fetch the first page of the open view (All Views lists nothing from the API).
    setSearchQuery('');
    setDebouncedSearch('');
    lastSearchRef.current = '';
    setCurrentPage(1);
    fetchFiles(next.list, {
      limit: pageSizeRef.current,
      offset: 0,
      search: '',
      workspaceId,
    });
  }, [fetchFiles, activeSource, setError, workspaceId]);

  // Drop selections that no longer exist (after navigation or deletion).
  useEffect(() => {
    setSelectedFiles((prev) => prev.filter((p) => files.some((f) => f.path === p)));
  }, [files]);

  // Warn the user before leaving while an upload is in progress.
  useEffect(() => {
    if (!uploadProgress?.active) return;
    const handler = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, [uploadProgress?.active]);

  const INTERNAL_DRAG_MIME = 'application/x-nexus-file';

  const isInternalDrag = (e: React.DragEvent) =>
    e.dataTransfer.types.includes(INTERNAL_DRAG_MIME);

  // Drag and drop handlers (external upload only — internal moves bubble up but are ignored here)
  const handleDragOver = useCallback((e: React.DragEvent) => {
    if (isInternalDrag(e)) return;
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(true);
  }, []);

  const handleDragLeave = useCallback((e: React.DragEvent) => {
    if (isInternalDrag(e)) return;
    e.preventDefault();
    e.stopPropagation();
    // Moving between the zone's own children (rows, the overlay) is no leave: hiding
    // the overlay there made it flicker, and a drop on it then opened the file.
    if (!leavesDropZone(e.currentTarget, e.relatedTarget)) return;
    setIsDragging(false);
  }, []);

  // Files dropped anywhere else on the page are not opened by the browser.
  useEffect(() => {
    const keepFilesInPage = (event: DragEvent) => {
      // The drop zone handles its own drags (and marks them handled).
      if (event.defaultPrevented || !event.dataTransfer) return;
      if (!carriesExternalFiles(Array.from(event.dataTransfer.types))) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'none';
    };
    const endDrag = (event: DragEvent) => {
      keepFilesInPage(event);
      setIsDragging(false);
    };
    window.addEventListener('dragover', keepFilesInPage);
    window.addEventListener('drop', endDrag);
    return () => {
      window.removeEventListener('dragover', keepFilesInPage);
      window.removeEventListener('drop', endDrag);
    };
  }, []);

  const handleDrop = useCallback(async (e: React.DragEvent) => {
    if (isInternalDrag(e)) return;
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
    if (isSystemPath(currentPath)) {
      setError(SYSTEM_FILES_READ_ONLY);
      return;
    }

    const items = e.dataTransfer.items;
    if (items && items.length > 0 && typeof items[0].webkitGetAsEntry === 'function') {
      const entries: FileSystemEntry[] = [];
      for (let i = 0; i < items.length; i++) {
        const entry = items[i].webkitGetAsEntry();
        if (entry) entries.push(entry);
      }
      if (entries.length > 0) {
        const collected = await collectEntries(entries);
        if (collected.length > 0) {
          await uploadFiles(collected);
        }
        return;
      }
    }

    const droppedFiles = e.dataTransfer.files;
    if (droppedFiles.length > 0) {
      await uploadFiles(droppedFiles);
    }
  }, [uploadFiles, currentPath, setError]);

  // Internal move via drag onto a folder row.
  const handleRowDragStart = (e: React.DragEvent, file: FileInfo) => {
    // System files are read-only: they cannot be moved.
    if (isSystemPath(file.path)) {
      e.preventDefault();
      return;
    }
    e.dataTransfer.setData(INTERNAL_DRAG_MIME, file.path);
    e.dataTransfer.effectAllowed = 'move';
  };

  const handleFolderDragOver = (e: React.DragEvent, folder: FileInfo) => {
    if (!isInternalDrag(e) || isSystemPath(folder.path)) return;
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect = 'move';
    setDropTargetPath(folder.path);
  };

  const handleFolderDragLeave = (e: React.DragEvent, folder: FileInfo) => {
    if (!isInternalDrag(e)) return;
    e.stopPropagation();
    setDropTargetPath((current) => (current === folder.path ? null : current));
  };

  const handleFolderDrop = async (e: React.DragEvent, folder: FileInfo) => {
    if (!isInternalDrag(e)) return;
    e.preventDefault();
    e.stopPropagation();
    setDropTargetPath(null);

    const sourcePath = e.dataTransfer.getData(INTERNAL_DRAG_MIME);
    if (!sourcePath || isSystemPath(sourcePath) || isSystemPath(folder.path)) return;
    // dataTransfer.getData isn't always available during dragover, so re-validate here
    const sourceParent = sourcePath.includes('/') ? sourcePath.slice(0, sourcePath.lastIndexOf('/')) : '';
    if (
      sourcePath === folder.path ||
      sourceParent === folder.path ||
      folder.path === sourcePath ||
      folder.path.startsWith(`${sourcePath}/`)
    ) {
      return;
    }
    const name = sourcePath.includes('/') ? sourcePath.slice(sourcePath.lastIndexOf('/') + 1) : sourcePath;
    const newPath = `${folder.path}/${name}`;
    await renameFile(sourcePath, newPath);
  };

  const handleFileInputChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const selectedFiles = e.target.files;
    if (isSystemPath(currentPath)) {
      setError(SYSTEM_FILES_READ_ONLY);
      if (fileInputRef.current) fileInputRef.current.value = '';
      return;
    }
    if (selectedFiles && selectedFiles.length > 0) {
      await uploadFiles(selectedFiles);
      // Reset input
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
    }
  };

  // Generate unique name if the proposed name already exists
  const getUniqueName = (baseName: string, extension: string = '') => {
    const existingNames = new Set(files.map((f) => f.name.toLowerCase()));
    let name = extension ? `${baseName}${extension}` : baseName;
    let counter = 1;
    
    while (existingNames.has(name.toLowerCase())) {
      name = extension ? `${baseName}-${counter}${extension}` : `${baseName}-${counter}`;
      counter++;
    }
    return name;
  };

  const handleNewFile = async () => {
    const defaultName = getUniqueName('untitled', '.txt');
    const name = await prompt({
      title: t('newFile'),
      description: t('newFileDescription'),
      defaultValue: defaultName,
      confirmLabel: tc('create'),
    });
    if (name) {
      const fullPath = currentPath ? `${currentPath}/${name}` : name;
      if (isSystemPath(fullPath)) {
        setError(SYSTEM_FILES_READ_ONLY);
        return;
      }
      await createFile(fullPath);
    }
  };

  const handleNewFolder = async () => {
    const defaultName = getUniqueName('new-folder');
    const name = await prompt({
      title: t('newFolder'),
      description: t('newFolderDescription'),
      defaultValue: defaultName,
      confirmLabel: tc('create'),
    });
    if (name) {
      const fullPath = currentPath ? `${currentPath}/${name}` : name;
      if (isSystemPath(fullPath)) {
        setError(SYSTEM_FILES_READ_ONLY);
        return;
      }
      await createFolder(fullPath);
    }
  };

  const handleRename = async (file: FileInfo) => {
    if (isSystemPath(file.path)) return;
    const existingNames = new Set(files.map((f) => f.name.toLowerCase()));
    const newName = await prompt({
      title: tc('rename'),
      description: t('renameDescription', { name: file.name }),
      defaultValue: file.name,
      confirmLabel: tc('rename'),
    });
    if (newName && newName !== file.name) {
      if (existingNames.has(newName.toLowerCase()) && newName.toLowerCase() !== file.name.toLowerCase()) {
        // Show a second prompt with the error -- re-trigger rename
        await prompt({
          title: t('nameExists'),
          description: t('nameExistsDescription', { name: newName }),
          defaultValue: newName,
          confirmLabel: tc('rename'),
        }).then(async (retryName) => {
          if (retryName && retryName !== file.name) {
            if (isSystemPath(retryName)) {
              setError(SYSTEM_FILES_READ_ONLY);
              return;
            }
            const parentPath = file.path.substring(0, file.path.lastIndexOf('/'));
            const newPath = parentPath ? `${parentPath}/${retryName}` : retryName;
            await renameFile(file.path, newPath);
          }
        });
        return;
      }

      if (isSystemPath(newName)) {
        setError(SYSTEM_FILES_READ_ONLY);
        return;
      }
      const parentPath = file.path.substring(0, file.path.lastIndexOf('/'));
      const newPath = parentPath ? `${parentPath}/${newName}` : newName;
      await renameFile(file.path, newPath);
    }
  };

  const handleDelete = async (file: FileInfo) => {
    if (isSystemPath(file.path)) return;
    const confirmed = await confirm({
      title: tc('deleteNamedConfirm', { name: file.name }),
      description: file.type === 'folder' ? t('deleteFolderDescription') : t('deleteFileDescription'),
      confirmLabel: tc('delete'),
      destructive: true,
    });
    if (confirmed) {
      await deleteFile(file.path);
    }
  };

  const handleDeleteSelected = async () => {
    // System files are read-only: a selection that includes one skips it.
    const deletable = selectedFiles.filter((path) => !isSystemPath(path));
    if (deletable.length === 0) return;
    const count = deletable.length;
    const confirmed = await confirm({
      title: t('deleteSelectedTitle', { count }),
      description: t('deleteSelectedDescription'),
      confirmLabel: tc('delete'),
      destructive: true,
    });
    if (!confirmed) return;
    // Delete sequentially so a single failure doesn't abandon the rest.
    for (const path of deletable) {
      await deleteFile(path);
    }
    setSelectedFiles([]);
  };

  // Views paginate on the server (the store fetches one page at a time), and
  // search + sort are applied there too, so `files` is already the filtered,
  // sorted current page.
  const filteredFiles = files;
  const pageCount = filesTotal;
  const totalPages = Math.max(1, Math.ceil(pageCount / pageSize));
  const safePage = Math.min(currentPage, totalPages);
  const pageStart = (safePage - 1) * pageSize;
  const pagedFiles = filteredFiles;
  // Range shown in the pagination footer ("X–Y of N").
  const rangeStart = pageCount === 0 ? 0 : pageStart + 1;
  const rangeEnd = pageStart + pagedFiles.length;

  const goToPage = useCallback(
    (page: number) => {
      const clamped = Math.max(1, page);
      setCurrentPage(clamped);
      fetchFiles(currentPath, {
        limit: pageSize,
        offset: (clamped - 1) * pageSize,
        search: debouncedSearch,
      });
    },
    [fetchFiles, currentPath, pageSize, debouncedSearch],
  );

  const changePageSize = (size: number) => {
    setPageSize(size);
    setCurrentPage(1);
    fetchFiles(currentPath, { limit: size, offset: 0, search: debouncedSearch });
  };

  // Sort a column. setFilesSort updates the persisted preference synchronously,
  // so the follow-up fetch (which reads sort from the store) uses the new order.
  const handleSort = (column: FileSortKey) => {
    setFilesSort(column);
    setCurrentPage(1);
    fetchFiles(currentPath, { limit: pageSize, offset: 0, search: debouncedSearch });
  };

  // Header cell that sorts its column, with an active-direction arrow.
  const SortHeader = ({ column, label }: { column: FileSortKey; label: string }) => {
    const active = filesSortBy === column;
    return (
      <button
        type="button"
        onClick={() => handleSort(column)}
        className={cn('files-browse-table-sort-btn', active && 'is-active')}
      >
        {label}
        {active &&
          (filesSortDir === 'asc' ? <ArrowUp size={12} /> : <ArrowDown size={12} />)}
      </button>
    );
  };

  // Navigate into a folder / breadcrumb target: clear any search, reset to page 1
  // and fetch the first server page. Used by the JSX click handlers below.
  const navigateToPath = useCallback(
    (path: string) => {
      // Folder navigation returns to the listing; drop any canvas preview.
      setPdfViewerFileName(null);
      setPdfViewerError(null);
      setPdfViewerDownloadFile(null);
      setPdfViewerLoading(false);
      setPdfViewerUrl((url) => {
        if (url) URL.revokeObjectURL(url);
        return null;
      });
      setImageViewerFileName(null);
      setImageViewerError(null);
      setImageViewerLoading(false);
      setImageViewerUrl((url) => {
        if (url) URL.revokeObjectURL(url);
        return null;
      });
      setTextViewerFileName(null);
      setTextViewerContent('');
      setTextViewerError(null);
      setTextViewerLoading(false);
      setTextViewerIsHtml(false);
      setHtmlPreview(true);
      setSearchQuery('');
      setDebouncedSearch('');
      lastSearchRef.current = '';
      setCurrentPage(1);
      fetchFiles(path, { limit: pageSizeRef.current, offset: 0, search: '' });
    },
    [fetchFiles],
  );

  // Reset to the first page whenever the search box changes (both modes).
  useEffect(() => {
    setCurrentPage(1);
  }, [searchQuery]);

  // Server-side search: refetch the first page when the debounced term changes.
  // Guarded against the last-fetched term so navigation/mount fetches (which
  // already carry the right search) don't trigger a redundant round-trip.
  useEffect(() => {
    if (debouncedSearch === lastSearchRef.current) return;
    lastSearchRef.current = debouncedSearch;
    setCurrentPage(1);
    fetchFiles(currentPath, { limit: pageSizeRef.current, offset: 0, search: debouncedSearch });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedSearch]);

  // After the total shrinks (e.g. deleting the last item on the last page), pull
  // the current page back into range and reload it.
  useEffect(() => {
    const maxPage = Math.max(1, Math.ceil(filesTotal / pageSize));
    if (currentPage > maxPage) {
      setCurrentPage(maxPage);
      fetchFiles(currentPath, {
        limit: pageSize,
        offset: (maxPage - 1) * pageSize,
        search: lastSearchRef.current,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filesTotal]);

  const toggleSelectFile = (path: string) => {
    setSelectedFiles((prev) =>
      prev.includes(path) ? prev.filter((p) => p !== path) : [...prev, path]
    );
  };

  // Select-all operates on the currently visible page so the header checkbox
  // reflects what the user can actually see.
  const allSelected =
    pagedFiles.length > 0 && pagedFiles.every((f) => selectedFiles.includes(f.path));
  const someSelected = selectedFiles.length > 0 && !allSelected;

  const toggleSelectAll = () => {
    const pagePaths = pagedFiles.map((f) => f.path);
    setSelectedFiles((prev) =>
      allSelected
        ? prev.filter((p) => !pagePaths.includes(p))
        : Array.from(new Set([...prev, ...pagePaths]))
    );
  };

  const formatSize = (bytes?: number) => {
    if (!bytes) return '—';
    return formatDownloadBytes(bytes, format);
  };

  const formatDate = (date?: string) => {
    if (!date) return '—';
    return mediumDate(format, date) || '—';
  };

  const getFileExtension = (name: string) => {
    const idx = name.lastIndexOf('.');
    return idx >= 0 ? name.slice(idx + 1).toLowerCase() : '';
  };

  const getFileIcon = (file: FileInfo, size = 16) => {
    if (file.type === 'folder') {
      return <Folder size={size} className="text-muted-foreground" />;
    }

    const ext = getFileExtension(file.name);
    const contentType = file.content_type?.toLowerCase() || '';

    if (ext === 'pdf') return <FileText size={size} className="text-red-500" />;
    if (['md', 'markdown'].includes(ext)) return <FileText size={size} className="text-sky-600" />;
    if (['ppt', 'pptx', 'key'].includes(ext)) return <Presentation size={size} className="text-orange-500" />;
    if (['txt', 'doc', 'docx', 'rtf'].includes(ext)) return <FileText size={size} className="text-blue-500" />;
    if (['xls', 'xlsx', 'xlsm', 'xlsb'].includes(ext)) return <FileSpreadsheet size={size} className="text-emerald-700" />;
    if (['csv', 'tsv'].includes(ext)) return <FileSpreadsheet size={size} className="text-emerald-500" />;
    if (['json', 'yaml', 'yml'].includes(ext)) return <FileJson size={size} className="text-amber-500" />;
    if (['zip', 'rar', '7z', 'tar', 'gz'].includes(ext)) return <FileArchive size={size} className="text-orange-500" />;
    if (['mp4', 'mov', 'avi', 'mkv', 'webm'].includes(ext) || contentType.startsWith('video/')) {
      return <FileVideo size={size} className="text-fuchsia-500" />;
    }
    if (['mp3', 'wav', 'ogg', 'flac', 'm4a'].includes(ext) || contentType.startsWith('audio/')) {
      return <FileAudio size={size} className="text-pink-500" />;
    }
    if (
      ['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg'].includes(ext) ||
      contentType.startsWith('image/')
    ) {
      return <FileImage size={size} className="text-violet-500" />;
    }
    if (
      ['js', 'jsx', 'ts', 'tsx', 'py', 'java', 'go', 'rs', 'rb', 'php', 'cs', 'cpp', 'c', 'h', 'sh', 'sql'].includes(ext)
    ) {
      return <FileCode2 size={size} className="text-cyan-500" />;
    }

    return <FileCode size={size} className="text-muted-foreground" />;
  };

  const isPdfFile = (file: FileInfo) =>
    file.type === 'file' && (
      file.name.toLowerCase().endsWith('.pdf') ||
      file.content_type === 'application/pdf'
    );

  const isImageFile = (file: FileInfo) => {
    if (file.type !== 'file') return false;
    const lowerName = file.name.toLowerCase();
    return (
      lowerName.endsWith('.png') ||
      lowerName.endsWith('.jpg') ||
      lowerName.endsWith('.jpeg') ||
      lowerName.endsWith('.gif') ||
      lowerName.endsWith('.webp') ||
      lowerName.endsWith('.svg') ||
      file.content_type?.startsWith('image/') === true
    );
  };

  const isHtmlFile = (file: FileInfo) => {
    if (file.type !== 'file') return false;
    const lowerName = file.name.toLowerCase();
    return (
      lowerName.endsWith('.html') ||
      lowerName.endsWith('.htm') ||
      file.content_type === 'text/html'
    );
  };

  const isMarkdownFile = (file: FileInfo) => {
    if (file.type !== 'file') return false;
    const lowerName = file.name.toLowerCase();
    return (
      lowerName.endsWith('.md') ||
      lowerName.endsWith('.markdown') ||
      lowerName.endsWith('.mdx') ||
      file.content_type === 'text/markdown'
    );
  };

  const isCsvFile = (file: FileInfo) => {
    if (file.type !== 'file') return false;
    const lowerName = file.name.toLowerCase();
    const ct = file.content_type?.toLowerCase() || '';
    return (
      lowerName.endsWith('.csv') ||
      lowerName.endsWith('.tsv') ||
      ct === 'text/csv' ||
      ct === 'text/tab-separated-values'
    );
  };

  // Extensions that are reliably plain text. Markdown/CSV are detected
  // separately so they can use dedicated previews instead of raw source.
  const TEXT_EXTENSIONS = new Set([
    'txt', 'log', 'rst', 'tex', 'csv', 'tsv',
    'json', 'jsonc', 'json5', 'ndjson', 'geojson',
    'yaml', 'yml', 'toml', 'ini', 'cfg', 'conf', 'properties', 'env',
    'xml', 'plist', 'svg', 'gql', 'graphql', 'proto',
    'html', 'htm', 'css', 'scss', 'sass', 'less', 'styl',
    'js', 'jsx', 'mjs', 'cjs', 'ts', 'tsx', 'vue', 'svelte', 'astro',
    'py', 'pyi', 'rb', 'go', 'rs', 'java', 'kt', 'kts', 'swift',
    'c', 'h', 'cc', 'cpp', 'hpp', 'cs', 'm', 'mm',
    'php', 'lua', 'r', 'jl', 'dart', 'sql', 'pl', 'pm',
    'sh', 'bash', 'zsh', 'fish', 'ps1', 'bat', 'cmd',
    'patch', 'diff', 'gitignore', 'gitattributes', 'editorconfig',
    'lock', 'in', 'mk',
  ]);

  // Filenames (no extension or special) that we know are text.
  const TEXT_FILENAMES = new Set([
    'dockerfile', 'makefile', 'rakefile', 'gemfile', 'procfile',
    'license', 'readme', 'changelog', 'authors', 'contributors', 'notice',
    '.gitignore', '.gitattributes', '.editorconfig', '.env', '.npmrc', '.nvmrc',
  ]);

  const isTextFile = (file: FileInfo) => {
    if (file.type !== 'file') return false;
    if (isMarkdownFile(file)) return true;
    const lowerName = file.name.toLowerCase();
    if (TEXT_FILENAMES.has(lowerName)) return true;
    const ext = getFileExtension(file.name);
    if (ext && TEXT_EXTENSIONS.has(ext)) return true;
    const ct = file.content_type?.toLowerCase() || '';
    if (ct.startsWith('text/')) return true;
    if (
      ct === 'application/json' ||
      ct === 'application/xml' ||
      ct === 'application/javascript' ||
      ct === 'application/x-yaml' ||
      ct === 'application/x-sh' ||
      ct.endsWith('+json') ||
      ct.endsWith('+xml')
    ) {
      return true;
    }
    return false;
  };

  // Office formats we render via server-side LibreOffice → PDF conversion.
  const OFFICE_PREVIEW_EXTENSIONS = new Set([
    'ppt', 'pptx', 'odp', 'key',
    'doc', 'docx', 'odt', 'rtf',
    'xls', 'xlsx', 'xlsm', 'xlsb', 'ods',
  ]);

  const isOfficeFile = (file: FileInfo) => {
    if (file.type !== 'file') return false;
    return OFFICE_PREVIEW_EXTENSIONS.has(getFileExtension(file.name));
  };

  /** Which kind of office file it is, for "Preview Document" and the like. */
  const officeKind = (file: FileInfo): 'document' | 'spreadsheet' | 'presentation' => {
    const ext = getFileExtension(file.name);
    if (['doc', 'docx', 'odt', 'rtf'].includes(ext)) return 'document';
    if (['xls', 'xlsx', 'xlsm', 'xlsb', 'ods'].includes(ext)) return 'spreadsheet';
    return 'presentation';
  };

  const openPdfViewer = async (file: FileInfo) => {
    if (!isPdfFile(file)) return;
    clearImageViewerState();
    clearTextViewerState();
    setPdfViewerError(null);
    setPdfViewerLoading(true);
    setPdfViewerFileName(file.name);
    setPdfViewerDownloadFile(null);

    if (pdfViewerUrl) {
      URL.revokeObjectURL(pdfViewerUrl);
      setPdfViewerUrl(null);
    }

    try {
      const encodedPath = file.path.split('/').map(encodeURIComponent).join('/');
      const response = await authFetch(
        `/api/files/raw/${encodedPath}?${fileQueryParams}`
      );
      if (!response.ok) {
        throw new Error(String(response.status));
      }
      const blob = await response.blob();
      const blobUrl = URL.createObjectURL(
        blob.type ? blob : new Blob([blob], { type: 'application/pdf' })
      );
      setPdfViewerUrl(blobUrl);
    } catch (error) {
      setPdfViewerError(t('pdfFailed'));
    } finally {
      setPdfViewerLoading(false);
    }
  };

  const closePdfViewer = () => {
    clearPdfViewerState();
  };

  const openOfficePreview = async (file: FileInfo) => {
    if (!isOfficeFile(file)) return;
    clearImageViewerState();
    clearTextViewerState();
    setPdfViewerError(null);
    setPdfViewerLoading(true);
    setPdfViewerFileName(t('pdfPreviewName', { name: file.name }));
    setPdfViewerDownloadFile(file);

    if (pdfViewerUrl) {
      URL.revokeObjectURL(pdfViewerUrl);
      setPdfViewerUrl(null);
    }

    try {
      const encodedPath = file.path.split('/').map(encodeURIComponent).join('/');
      // The server converts for up to 60 s: a long read, under its own bound (#2065).
      const response = await authFetch(
        `/api/files/preview/pdf/${encodedPath}?${fileQueryParams}`,
        {},
        { timeoutMs: LONG_READ_TIMEOUT_MS },
      );
      if (!response.ok) {
        throw new Error(String(response.status));
      }
      const blob = await response.blob();
      const blobUrl = URL.createObjectURL(
        blob.type ? blob : new Blob([blob], { type: 'application/pdf' })
      );
      setPdfViewerUrl(blobUrl);
    } catch (error) {
      setPdfViewerFileName(null);
      setPdfViewerDownloadFile(null);
      setPdfViewerLoading(false);
      // Graceful fallback: download original presentation when conversion is unavailable.
      await downloadFileToDesktop(file);
      return;
    } finally {
      setPdfViewerLoading(false);
    }
  };

  const openImageViewer = async (file: FileInfo) => {
    if (!isImageFile(file)) return;
    clearPdfViewerState();
    clearTextViewerState();
    setImageViewerError(null);
    setImageViewerLoading(true);
    setImageViewerFileName(file.name);

    if (imageViewerUrl) {
      URL.revokeObjectURL(imageViewerUrl);
      setImageViewerUrl(null);
    }

    try {
      const encodedPath = file.path.split('/').map(encodeURIComponent).join('/');
      const response = await authFetch(
        `/api/files/raw/${encodedPath}?${fileQueryParams}`
      );
      if (!response.ok) {
        throw new Error(String(response.status));
      }
      const blob = await response.blob();
      const blobUrl = URL.createObjectURL(blob);
      setImageViewerUrl(blobUrl);
    } catch (error) {
      setImageViewerError(t('imageFailed'));
    } finally {
      setImageViewerLoading(false);
    }
  };

  const closeImageViewer = () => {
    clearImageViewerState();
  };

  const openTextViewer = async (file: FileInfo) => {
    if (!isTextFile(file)) return;
    clearPdfViewerState();
    clearImageViewerState();
    const mode: 'markdown' | 'csv' | 'code' = isMarkdownFile(file)
      ? 'markdown'
      : isCsvFile(file)
        ? 'csv'
        : 'code';
    const html = isHtmlFile(file);
    setTextViewerError(null);
    setTextViewerLoading(true);
    setTextViewerFileName(file.name);
    setTextViewerMode(mode);
    setTextViewerIsHtml(html);
    setHtmlPreview(html); // HTML opens rendered; user can toggle to source
    setTextViewerContent('');

    try {
      const encodedPath = file.path.split('/').map(encodeURIComponent).join('/');
      const response = await authFetch(
        `/api/files/${encodedPath}?${fileQueryParams}`
      );
      if (!response.ok) {
        throw new Error(response.status === 415 || response.status === 422 ? 'not-text' : String(response.status));
      }
      const data = await response.json();
      setTextViewerContent(typeof data.content === 'string' ? data.content : '');
    } catch (error) {
      setTextViewerError(error instanceof Error && error.message === 'not-text' ? t('notText') : t('previewFailed'));
    } finally {
      setTextViewerLoading(false);
    }
  };

  const closeTextViewer = () => {
    clearTextViewerState();
  };

  const closeActivePreview = () => {
    clearPdfViewerState();
    clearImageViewerState();
    clearTextViewerState();
  };

  const saveBlobToDesktop = (blob: Blob, name: string) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  const downloadFileToDesktop = async (file: FileInfo) => {
    if (file.type !== 'file') return;
    const encodedPath = file.path.split('/').map(encodeURIComponent).join('/');
    const result = await downloadBlob(
      () => authFetch(`/api/files/raw/${encodedPath}?${fileQueryParams}`),
      'file',
    );
    if (result.ok) saveBlobToDesktop(result.blob, file.name);
    else setError(result.message);
  };

  // A folder is zipped by the API while it downloads (#1786): the row says so
  // until the browser has the file, and a second click waits for the first. Past
  // the limits of a download made at once, it is prepared in the background (S2).
  const downloadFolderToDesktop = async (folder: FileInfo) => {
    if (folder.type !== 'folder' || preparingDownloads.has(folder.path)) return;
    setPreparingDownloads((prev) => new Set(prev).add(folder.path));
    const toastId = toast({
      title: msg('files.browse.preparingZip', { name: folder.name }),
      detail: msg('files.browse.preparingZipDetail'),
    });
    try {
      const encodedPath = folder.path.split('/').map(encodeURIComponent).join('/');
      const result = await downloadBlob(
        // A folder archive: a long read, under its own bound (#2065).
        () => authFetch(`/api/files/archive/${encodedPath}?${fileQueryParams}`, {}, { timeoutMs: LONG_READ_TIMEOUT_MS }),
        'folder',
      );
      if (result.ok) saveBlobToDesktop(result.blob, `${folder.name}.zip`);
      else if (canPrepareInBackground(result.failure) && !viewFlagActive()) setArchiveFolder(folder);
      else setError(result.message);
    } finally {
      dismissToast(toastId);
      setPreparingDownloads((prev) => {
        const next = new Set(prev);
        next.delete(folder.path);
        return next;
      });
    }
  };

  const isExtractableArchive = (file: FileInfo) => {
    if (file.type !== 'file') return false;
    const lower = file.name.toLowerCase();
    return (
      lower.endsWith('.zip') ||
      lower.endsWith('.tar') ||
      lower.endsWith('.tgz') ||
      lower.endsWith('.tar.gz')
    );
  };

  const extractArchiveInPlace = async (file: FileInfo) => {
    if (!isExtractableArchive(file)) return;
    try {
      const encodedPath = file.path.split('/').map(encodeURIComponent).join('/');
      const response = await authFetch(
        `/api/files/extract/${encodedPath}?${fileQueryParams}`,
        { method: 'POST' },
      );
      if (!response.ok) {
        let detail: string | null = null;
        try {
          const data = await response.json();
          if (data?.detail) detail = data.detail;
        } catch {
          /* ignore */
        }
        throw detail ? new Error(detail) : new UserError(msg('files.browse.extractFailed'));
      }
      const extracted = (await response.json().catch(() => null)) as { path?: string } | null;
      invalidateFolderStats(extracted?.path ?? file.path);
      await refreshFiles();
    } catch (error) {
      setError(error instanceof UserError ? error.text : error instanceof Error ? error.message : msg('files.browse.extractFailed'));
    }
  };

  const handleRefresh = () => {
    // All Views asks again which views are open; a view reloads its folder.
    if (isViewsRoot) void useFileViewsStore.getState().load(workspaceId, { force: true });
    else refreshFiles();
  };

  const openFileItem = (file: FileInfo) => {
    if (file.type === 'folder') {
      clearPdfViewerState();
      clearImageViewerState();
      clearTextViewerState();
      navigateToPath(file.path);
    } else if (isOfficeFile(file)) {
      openOfficePreview(file);
    } else if (isImageFile(file)) {
      openImageViewer(file);
    } else if (isPdfFile(file)) {
      openPdfViewer(file);
    } else if (isTextFile(file)) {
      openTextViewer(file);
    } else {
      openFile(file.path);
    }
  };

  // A file is starred with the view it is in (never All Views, which lists views).
  const starFile = (file: FileInfo) => {
    if (!isFileViewSource(activeSource)) return;
    starItem({ path: file.path, name: file.name, type: file.type, source: activeSource, workspaceId });
  };

  const renderFileContextMenu = (file: FileInfo, menuClassName?: string) => {
    const starred = starredItems.some(
      (i) => i.path === file.path && i.workspaceId === workspaceId
    );
    // System files are read-only: view, star and download only.
    const readOnly = isSystemPath(file.path);
    return (
      <div className={cn('files-browse-row-actions', menuClassName)}>
        <button
          type="button"
          title={starred ? t('unstar') : t('star')}
          onClick={(e) => {
            e.stopPropagation();
            if (starred) {
              unstarItem(file.path, workspaceId);
            } else {
              starFile(file);
            }
          }}
          className={cn(
            'files-browse-row-action-btn files-browse-row-action-star',
            starred && 'is-starred',
          )}
        >
          <Star size={14} className={starred ? 'fill-current' : ''} />
        </button>
        <button
          type="button"
          title={file.type === 'folder' ? t('downloadZip') : tc('download')}
          onClick={(e) => {
            e.stopPropagation();
            if (file.type === 'folder') {
              downloadFolderToDesktop(file);
            } else {
              downloadFileToDesktop(file);
            }
          }}
          className="files-browse-row-action-btn files-browse-row-action-download"
        >
          <Download size={14} />
        </button>
        {isExtractableArchive(file) && !readOnly && (
          <button
            type="button"
            title={t('unzip')}
            onClick={(e) => {
              e.stopPropagation();
              extractArchiveInPlace(file);
            }}
            className="files-browse-row-action-btn"
          >
            <PackageOpen size={14} />
          </button>
        )}
        <button
          type="button"
          title={t('moreOptions')}
          onClick={(e) => {
            e.stopPropagation();
            setActiveContextMenu(activeContextMenu === file.path ? null : file.path);
          }}
          className="files-browse-row-action-btn"
        >
          <MoreVertical size={14} />
        </button>
        {activeContextMenu === file.path && (
          <div className="files-browse-row-context-menu">
            {isOfficeFile(file) && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveContextMenu(null);
                  openOfficePreview(file);
                }}
                className="files-browse-row-context-item"
              >
                <Eye size={14} />
                {t('previewOffice', { kind: officeKind(file) })}
              </button>
            )}
            {isPdfFile(file) && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveContextMenu(null);
                  openPdfViewer(file);
                }}
                className="files-browse-row-context-item"
              >
                <Eye size={14} />
                {t('viewPdf')}
              </button>
            )}
            {isImageFile(file) && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveContextMenu(null);
                  openImageViewer(file);
                }}
                className="files-browse-row-context-item"
              >
                <Eye size={14} />
                {t('viewImage')}
              </button>
            )}
            {isTextFile(file) && !isPdfFile(file) && !isImageFile(file) && !isOfficeFile(file) && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveContextMenu(null);
                  openTextViewer(file);
                }}
                className="files-browse-row-context-item"
              >
                <Eye size={14} />
                {isMarkdownFile(file)
                  ? t('viewMarkdown')
                  : isCsvFile(file)
                    ? t('viewSpreadsheet')
                    : tc('preview')}
              </button>
            )}
            {starred ? (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveContextMenu(null);
                  unstarItem(file.path, workspaceId);
                }}
                className="files-browse-row-context-item"
              >
                <Star size={14} />
                {t('unstar')}
              </button>
            ) : (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveContextMenu(null);
                  starFile(file);
                }}
                className="files-browse-row-context-item"
              >
                <Star size={14} />
                {t('star')}
              </button>
            )}
            {file.type === 'file' && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveContextMenu(null);
                  downloadFileToDesktop(file);
                }}
                className="files-browse-row-context-item"
              >
                <Download size={14} />
                {tc('download')}
              </button>
            )}
            {isExtractableArchive(file) && !readOnly && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveContextMenu(null);
                  extractArchiveInPlace(file);
                }}
                className="files-browse-row-context-item"
              >
                <PackageOpen size={14} />
                {t('unzip')}
              </button>
            )}
            {file.type === 'folder' && statsContext && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveContextMenu(null);
                  setDetailsFolder(file);
                }}
                className="files-browse-row-context-item"
              >
                <Info size={14} />
                {tc('details')}
              </button>
            )}
            {file.type === 'folder' && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveContextMenu(null);
                  downloadFolderToDesktop(file);
                }}
                className="files-browse-row-context-item"
              >
                <Download size={14} />
                {t('downloadZip')}
              </button>
            )}
            {file.type === 'folder' && !viewFlagActive() && (
              <button
                type="button"
                data-testid="files-prepare-archive"
                onClick={(e) => {
                  e.stopPropagation();
                  setActiveContextMenu(null);
                  setArchiveFolder(file);
                }}
                className="files-browse-row-context-item"
              >
                <Archive size={14} />
                {t('prepareArchive')}
              </button>
            )}
            {readOnly ? (
              <p className="files-browse-row-context-item text-muted-foreground" title={text(SYSTEM_FILES_READ_ONLY)}>
                {t('systemFile')}
              </p>
            ) : (
              <>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setActiveContextMenu(null);
                    handleRename(file);
                  }}
                  className="files-browse-row-context-item"
                >
                  {tc('rename')}
                </button>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setActiveContextMenu(null);
                    handleDelete(file);
                  }}
                  className="files-browse-row-context-item files-browse-row-context-item-destructive"
                >
                  {tc('delete')}
                </button>
              </>
            )}
          </div>
        )}
      </div>
    );
  };

  return (
    <>
    {promptDialog}
    {confirmDialog}
    {archiveFolder ? (
      <PrepareArchiveDialog
        key={archiveFolder.path}
        folder={archiveFolder}
        workspaceId={workspaceId}
        scope={filesScope}
        onClose={() => setArchiveFolder(null)}
      />
    ) : null}
    {myDownloadsOpen ? <MyDownloadsDialog onClose={() => setMyDownloadsOpen(false)} /> : null}
    {detailsFolder && statsContext ? (
      <FolderDetailsDialog
        key={detailsFolder.path}
        folder={detailsFolder}
        context={statsContext}
        onClose={() => setDetailsFolder(null)}
      />
    ) : null}
    <div className="files-browse-root" data-spacing={spacing.value}>
      <Header
        title={driveLabel}
        nav={
          <FilesMenuBar
            isViewsRoot={isViewsRoot}
            loading={loading}
            viewMode={viewMode}
            onViewModeChange={setViewMode}
            spacing={spacing.value}
            onSpacingChange={setSpacing}
            onNewFile={() => void handleNewFile()}
            onNewFolder={() => void handleNewFolder()}
            onUpload={() => fileInputRef.current?.click()}
            onRefresh={() => {
              handleRefresh();
              requestFilesExplorerRefresh();
            }}
            onOpenDriveSettings={() => router.push(DRIVE_SETTINGS_PATH)}
            onOpenMyDownloads={() => setMyDownloadsOpen(true)}
            showMyDownloads={!viewFlagActive()}
            showDriveSettings={showDriveSettings}
            isSystemFolder={isSystemPath(currentPath)}
            showSystemFiles={showSystemFiles}
            onShowSystemFilesChange={(show) => {
              setShowSystemFiles(show);
              // Views filter on the server.
              if (!isViewsRoot) goToPage(1);
              requestFilesExplorerRefresh();
            }}
          />
        }
      />

      {/* Error banner */}
      {error && (
        <div className="files-browse-error-banner">
          <span>{text(error)}</span>
          <button
            type="button"
            onClick={() => setError(null)}
            className="files-browse-error-banner-dismiss"
          >
            {tc('dismiss')}
          </button>
        </div>
      )}

      <div className="files-browse-body">
        <input
          ref={fileInputRef}
          type="file"
          multiple
          onChange={handleFileInputChange}
          className="files-browse-hidden-input"
        />

        {/* Mobile chrome (TopNav app menu is desktop-only) */}
        <div className="files-browse-toolbar-wrap files-browse-toolbar-wrap-mobile">
          <FilesMobileToolbar
            isViewsRoot={isViewsRoot}
            loading={loading}
            searchQuery={searchQuery}
            onSearchChange={setSearchQuery}
            viewMode={viewMode}
            onViewModeChange={(mode) => {
              setViewMode(mode);
              setToolbarMenuOpen(false);
            }}
            onRefresh={handleRefresh}
            onAddClick={() => setAddSheetOpen(true)}
            menuOpen={toolbarMenuOpen}
            onMenuToggle={(e) => {
              e.stopPropagation();
              setToolbarMenuOpen((open) => !open);
            }}
          />
        </div>

        {/* Desktop canvas chrome: path + search (File/View live in app nav) */}
        <div className="files-browse-canvas-chrome">
          {isPreviewOpen ? (
            <div className="files-browse-preview-chrome" aria-label={t('filePreview')}>
              <button
                type="button"
                onClick={closeActivePreview}
                className="files-browse-preview-back"
                aria-label={t('backToFolder')}
              >
                <ArrowLeft size={14} />
                <span>{tc('back')}</span>
              </button>
              <span className="files-browse-preview-filename" title={previewFileName ?? undefined}>
                {previewFileName}
              </span>
              <div className="files-browse-preview-chrome-actions">
                {textViewerIsHtml && textViewerFileName && (
                  <div className="files-browse-preview-toggle">
                    <button
                      type="button"
                      onClick={() => setHtmlPreview(true)}
                      title={tc('preview')}
                      aria-label={t('previewHtml')}
                      className={cn(
                        'files-browse-preview-toggle-btn',
                        htmlPreview && 'is-active',
                      )}
                    >
                      <Eye size={14} />
                    </button>
                    <button
                      type="button"
                      onClick={() => setHtmlPreview(false)}
                      title={t('viewSource')}
                      aria-label={t('viewHtmlSource')}
                      className={cn(
                        'files-browse-preview-toggle-btn',
                        !htmlPreview && 'is-active',
                      )}
                    >
                      <Code size={14} />
                    </button>
                  </div>
                )}
                {pdfViewerDownloadFile && (
                  <button
                    type="button"
                    onClick={() => downloadFileToDesktop(pdfViewerDownloadFile)}
                    className="files-browse-preview-action-btn"
                  >
                    <Download size={12} />
                    {t('downloadOriginal')}
                  </button>
                )}
                <button
                  type="button"
                  onClick={closeActivePreview}
                  className="files-browse-preview-close"
                  aria-label={t('closePreview')}
                >
                  <X size={16} />
                </button>
              </div>
            </div>
          ) : (
            <>
          {(!isMobile || relativePath) && (
            <div className="files-browse-breadcrumb" aria-label={t('currentFolder')}>
              {showAllViewsCrumb && (
                <>
                  <button
                    type="button"
                    onClick={() => setActiveSource(ALL_VIEWS)}
                    className="files-browse-breadcrumb-link"
                    data-testid="files-breadcrumb-all-views"
                  >
                    {text(viewLabel(ALL_VIEWS))}
                  </button>
                  <span className="files-browse-breadcrumb-separator">/</span>
                </>
              )}
              <button
                type="button"
                onClick={() => {
                  if (!isViewsRoot) navigateToPath('');
                }}
                className={cn(
                  'files-browse-breadcrumb-link',
                  !relativePath && 'is-current',
                )}
              >
                {driveLabel}
              </button>
              {relativePath && relativePath.split('/').map((part, i, arr) => (
                <span key={i} className="files-browse-breadcrumb-segment">
                  <span className="files-browse-breadcrumb-separator">/</span>
                  <button
                    type="button"
                    onClick={() => {
                      const sub = arr.slice(0, i + 1).join('/');
                      // Send the storage-relative path so the API resolver anchors it
                      // under the view's root (server normalizes a leading root).
                      const fullPath = driveRoot ? `${driveRoot}/${sub}` : sub;
                      navigateToPath(fullPath);
                    }}
                    className={cn(
                      'files-browse-breadcrumb-link',
                      i === arr.length - 1 && 'is-current',
                    )}
                  >
                    {part}
                  </button>
                </span>
              ))}
            </div>
          )}

          <div className="files-browse-toolbar-desktop">
            <p className="files-browse-canvas-meta">
              {isViewsRoot
                ? tc('viewCount', { count: shownViewFolders.length })
                : loading && filteredFiles.length === 0
                  ? tc('loading')
                  : tc('items', { count: pageCount })}
            </p>
            <div className="files-browse-toolbar-search-wrap">
              <div className="files-browse-toolbar-search">
                <Search size={14} className="files-browse-toolbar-search-icon" />
                <input
                  type="search"
                  placeholder={t('searchPlaceholder')}
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="files-browse-toolbar-search-input"
                  aria-label={t('search')}
                />
              </div>
            </div>
          </div>
            </>
          )}
        </div>

        {/* Selection action bar (list view, desktop only — mobile has no row checkboxes) */}
        {!isPreviewOpen && viewMode === 'list' && !isViewsRoot && !isMobile && selectedFiles.length > 0 && (
          <div className="files-browse-selection-bar">
            <span className="files-browse-selection-count">
              {t('selected', { count: selectedFiles.length })}
            </span>
            <div className="files-browse-selection-actions">
              <button
                type="button"
                onClick={() => setSelectedFiles([])}
                className="files-browse-selection-btn"
              >
                {tc('clear')}
              </button>
              <button
                type="button"
                onClick={handleDeleteSelected}
                className="files-browse-selection-btn files-browse-selection-btn-destructive"
              >
                <Trash2 size={14} />
                {tc('delete')}
              </button>
            </div>
          </div>
        )}

        {/* Content */}
        <div 
          className={cn(
            'files-browse-content',
            isPreviewOpen && 'files-browse-content-preview',
            isDragging && 'is-dragging',
          )}
          onDragOver={isPreviewOpen || isViewsRoot ? undefined : handleDragOver}
          onDragLeave={isPreviewOpen || isViewsRoot ? undefined : handleDragLeave}
          onDrop={isPreviewOpen || isViewsRoot ? undefined : handleDrop}
        >
          {isPreviewOpen ? (
            <div className="files-browse-preview">
              {/* Mobile preview chrome (desktop chrome lives in files-browse-canvas-chrome) */}
              <div className="files-browse-preview-mobile-bar">
                <button
                  type="button"
                  onClick={closeActivePreview}
                  className="files-browse-preview-back"
                  aria-label={t('backToFolder')}
                >
                  <ArrowLeft size={14} />
                  <span>{tc('back')}</span>
                </button>
                <span className="files-browse-preview-filename" title={previewFileName ?? undefined}>
                  {previewFileName}
                </span>
                <button
                  type="button"
                  onClick={closeActivePreview}
                  className="files-browse-preview-close"
                  aria-label={t('closePreview')}
                >
                  <X size={16} />
                </button>
              </div>
              <div className="files-browse-preview-body">
                {pdfViewerFileName && (
                  <>
                    {pdfViewerLoading && (
                      <div className="files-browse-preview-status">{t('loadingPdf')}</div>
                    )}
                    {pdfViewerError && !pdfViewerLoading && (
                      <div className="files-browse-preview-status is-error">{pdfViewerError}</div>
                    )}
                    {pdfViewerUrl && !pdfViewerLoading && !pdfViewerError && (
                      <PdfViewer src={pdfViewerUrl} className="files-browse-preview-pdf" />
                    )}
                  </>
                )}
                {imageViewerFileName && (
                  <>
                    {imageViewerLoading && (
                      <div className="files-browse-preview-status">{t('loadingImage')}</div>
                    )}
                    {imageViewerError && !imageViewerLoading && (
                      <div className="files-browse-preview-status is-error">{imageViewerError}</div>
                    )}
                    {imageViewerUrl && !imageViewerLoading && !imageViewerError && (
                      <div className="files-browse-preview-image-wrap">
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={imageViewerUrl}
                          alt={imageViewerFileName}
                          className="files-browse-preview-image"
                        />
                      </div>
                    )}
                  </>
                )}
                {textViewerFileName && (
                  <>
                    {textViewerLoading && (
                      <div className="files-browse-preview-status">{t('loadingPreview')}</div>
                    )}
                    {textViewerError && !textViewerLoading && (
                      <div className="files-browse-preview-status is-error">{textViewerError}</div>
                    )}
                    {!textViewerLoading && !textViewerError && textViewerIsHtml && htmlPreview && (
                      <iframe
                        title={textViewerFileName ?? t('htmlPreview')}
                        srcDoc={textViewerContent}
                        sandbox="allow-scripts allow-popups allow-forms allow-modals"
                        className="files-browse-preview-html"
                      />
                    )}
                    {!textViewerLoading && !textViewerError && textViewerIsHtml && !htmlPreview && (
                      <pre className="files-browse-preview-code">{textViewerContent}</pre>
                    )}
                    {!textViewerLoading && !textViewerError && !textViewerIsHtml && textViewerMode === 'markdown' && (
                      <div className="files-browse-preview-markdown" dir="auto">
                        <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[linkedImages]} components={{ img: MarkdownImage }}>
                          {textViewerContent}
                        </ReactMarkdown>
                      </div>
                    )}
                    {!textViewerLoading && !textViewerError && !textViewerIsHtml && textViewerMode === 'csv' && (
                      <CsvPreview content={textViewerContent} fileName={textViewerFileName} />
                    )}
                    {!textViewerLoading && !textViewerError && !textViewerIsHtml && textViewerMode === 'code' && (
                      <pre className="files-browse-preview-code">{textViewerContent}</pre>
                    )}
                  </>
                )}
              </div>
            </div>
          ) : (
          <>
          {/* Drag overlay */}
          {isDragging && (
            <div className="files-browse-drag-overlay">
              <div className="files-browse-drag-panel">
                <Upload size={48} className="files-browse-drag-icon" />
                <p className="files-browse-drag-title">{t('dropTitle')}</p>
                <p className="files-browse-drag-subtitle">{t('dropSubtitle')}</p>
              </div>
            </div>
          )}

          {uploadProgress && (
            <div className="files-browse-upload-toast">
              <div className="files-browse-upload-header">
                <div className="files-browse-upload-header-inner">
                  <Upload
                    size={16}
                    className={cn(
                      'files-browse-upload-icon',
                      uploadProgress.active && 'is-active',
                    )}
                  />
                  <p className="files-browse-upload-title">
                    {uploadProgress.active
                      ? t('uploading', { current: uploadProgress.completed + 1, total: uploadProgress.total })
                      : uploadProgress.failed > 0
                        ? t('uploadedWithFailures', {
                            completed: uploadProgress.completed,
                            total: uploadProgress.total,
                            failed: uploadProgress.failed,
                          })
                        : t('uploaded', { count: uploadProgress.completed })}
                  </p>
                </div>
              </div>
              <div className="files-browse-upload-body">
                <div className="files-browse-upload-track">
                  <div
                    className="files-browse-upload-fill"
                    style={{
                      width: `${uploadProgress.total === 0 ? 0 : ((uploadProgress.completed + uploadProgress.failed) / uploadProgress.total) * 100}%`,
                    }}
                  />
                </div>
                {uploadProgress.currentName && (
                  <p className="files-browse-upload-filename" title={uploadProgress.currentName}>
                    {uploadProgress.currentName}
                  </p>
                )}
                {uploadProgress.active && (
                  <p className="files-browse-upload-hint">
                    {t('keepOpen')}
                  </p>
                )}
              </div>
            </div>
          )}

          {error && (
            <div className="files-browse-error-inline">
              {text(error)}
            </div>
          )}

          {isViewsRoot ? (
            <FilesViewsRoot
              folders={shownViewFolders}
              loading={viewsStatus === 'loading'}
              onOpen={(source) => setActiveSource(source)}
            />
          ) : loading && filteredFiles.length === 0 ? (
            <div className="files-browse-empty">
              <p className="files-browse-empty-state">{t('loadingFiles')}</p>
            </div>
          ) : filteredFiles.length === 0 ? (
            <div className="files-browse-empty">
              <h3 className="files-browse-empty-title">
                {searchQuery ? t('noMatchTitle') : t('emptyTitle')}
              </h3>
              <p className="files-browse-empty-text">
                {searchQuery ? t('noMatchText') : t('emptyText')}
              </p>
              {!searchQuery && (
                <div className="files-browse-empty-actions">
                  <div className="files-browse-empty-btn-row">
                    <button
                      type="button"
                      onClick={handleNewFile}
                      className="files-browse-empty-btn files-browse-empty-btn-primary"
                    >
                      <FileCode size={14} />
                      {t('newFile')}
                    </button>
                    <button
                      type="button"
                      onClick={handleNewFolder}
                      className="files-browse-empty-btn files-browse-empty-btn-outline"
                    >
                      <FolderPlus size={14} />
                      {t('newFolder')}
                    </button>
                    <button
                      type="button"
                      onClick={() => fileInputRef.current?.click()}
                      className="files-browse-empty-btn files-browse-empty-btn-outline"
                    >
                      <Upload size={14} />
                      {t('uploadFiles')}
                    </button>
                  </div>
                </div>
              )}
            </div>
          ) : viewMode === 'list' ? (
            <>
            {/* Desktop list — table */}
            <table className="files-browse-table">
              <thead>
                <tr className="files-browse-table-head-row">
                  <th className="files-browse-table-head-cell files-browse-table-head-cell-checkbox">
                    <input
                      type="checkbox"
                      aria-label={tc('selectAll')}
                      checked={allSelected}
                      ref={(el) => {
                        if (el) el.indeterminate = someSelected;
                      }}
                      onChange={toggleSelectAll}
                      className="files-browse-table-checkbox"
                    />
                  </th>
                  <th className="files-browse-table-head-cell">
                    <SortHeader column="name" label={tc('name')} />
                  </th>
                  <th className="files-browse-table-head-cell">
                    <SortHeader column="size" label={tc('size')} />
                  </th>
                  <th className="files-browse-table-head-cell">
                    <SortHeader column="modified" label={t('modified')} />
                  </th>
                  <th className="files-browse-table-head-cell files-browse-table-head-cell-actions"></th>
                </tr>
              </thead>
              <tbody>
                {pagedFiles.map((file) => (
                  <tr
                    key={file.path}
                    draggable
                    onDragStart={(e) => handleRowDragStart(e, file)}
                    onDragOver={file.type === 'folder' ? (e) => handleFolderDragOver(e, file) : undefined}
                    onDragLeave={file.type === 'folder' ? (e) => handleFolderDragLeave(e, file) : undefined}
                    onDrop={file.type === 'folder' ? (e) => handleFolderDrop(e, file) : undefined}
                    className={cn(
                      'files-browse-table-row',
                      selectedFiles.includes(file.path) && 'is-selected',
                      dropTargetPath === file.path && 'is-drop-target',
                    )}
                  >
                    <td className="files-browse-table-cell files-browse-table-cell-checkbox">
                      <input
                        type="checkbox"
                        aria-label={tc('selectNamed', { name: file.name })}
                        checked={selectedFiles.includes(file.path)}
                        onChange={() => toggleSelectFile(file.path)}
                        className="files-browse-table-checkbox"
                      />
                    </td>
                    <td className="files-browse-table-cell">
                      <button
                        type="button"
                        onClick={() => openFileItem(file)}
                        className="files-browse-table-name-btn"
                      >
                        <span className="files-browse-table-name-icon">{getFileIcon(file, 14)}</span>
                        <span className="files-browse-table-name-text">{file.name}</span>
                      </button>
                    </td>
                    <td className="files-browse-table-cell files-browse-table-cell-meta">
                      {file.type === 'folder' ? (
                        preparingDownloads.has(file.path) ? (
                          t('preparingDownload')
                        ) : (
                          <FolderSizeLabel path={file.path} context={statsContext} batcher={statsBatcher} />
                        )
                      ) : (
                        formatSize(file.size)
                      )}
                    </td>
                    <td className="files-browse-table-cell files-browse-table-cell-meta">
                      {formatDate(file.modified)}
                    </td>
                    <td className="files-browse-table-cell">
                      {renderFileContextMenu(file)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>

            <ul className="files-mobile-list" aria-label={tc('files')}>
              {pagedFiles.map((file) => (
                <FilesMobileRow
                  key={file.path}
                  file={file}
                  isDropTarget={dropTargetPath === file.path}
                  icon={getFileIcon(file, 20)}
                  sizeLabel={
                    preparingDownloads.has(file.path) ? (
                      t('preparingDownload')
                    ) : file.type === 'folder' ? (
                      <FolderSizeLabel path={file.path} context={statsContext} batcher={statsBatcher} />
                    ) : (
                      formatSize(file.size)
                    )
                  }
                  dateLabel={formatDate(file.modified)}
                  onOpen={() => openFileItem(file)}
                  onDragStart={(e) => handleRowDragStart(e, file)}
                  onDragOver={
                    file.type === 'folder'
                      ? (e) => handleFolderDragOver(e, file)
                      : undefined
                  }
                  onDragLeave={
                    file.type === 'folder'
                      ? (e) => handleFolderDragLeave(e, file)
                      : undefined
                  }
                  onDrop={
                    file.type === 'folder'
                      ? (e) => handleFolderDrop(e, file)
                      : undefined
                  }
                  actions={renderFileContextMenu(file)}
                />
              ))}
            </ul>
            </>
          ) : (
            /* Grid view */
            <div className="files-browse-grid">
              {pagedFiles.map((file) => (
                <div
                  key={file.path}
                  draggable
                  onDragStart={(e) => handleRowDragStart(e, file)}
                  onDragOver={file.type === 'folder' ? (e) => handleFolderDragOver(e, file) : undefined}
                  onDragLeave={file.type === 'folder' ? (e) => handleFolderDragLeave(e, file) : undefined}
                  onDrop={file.type === 'folder' ? (e) => handleFolderDrop(e, file) : undefined}
                  className={cn(
                    'files-browse-grid-item',
                    dropTargetPath === file.path && 'is-drop-target',
                  )}
                >
                  <button
                    type="button"
                    onClick={() => openFileItem(file)}
                    className="files-browse-grid-card"
                  >
                    {getFileIcon(file, 40)}
                    <span className="files-browse-grid-name">{file.name}</span>
                  </button>
                  {(() => {
                    const starred = starredItems.some(
                      (i) => i.path === file.path && i.workspaceId === workspaceId
                    );
                    return (
                      <button
                        type="button"
                        title={starred ? t('unstar') : t('star')}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (starred) {
                            unstarItem(file.path, workspaceId);
                          } else {
                            starFile(file);
                          }
                        }}
                        className={cn(
                          'files-browse-grid-star-btn',
                          starred && 'is-starred',
                        )}
                      >
                        <Star size={13} className={starred ? 'fill-current' : ''} />
                      </button>
                    );
                  })()}
                  <button
                    type="button"
                    title={file.type === 'folder' ? t('downloadZip') : tc('download')}
                    onClick={(e) => {
                      e.stopPropagation();
                      if (file.type === 'folder') {
                        downloadFolderToDesktop(file);
                      } else {
                        downloadFileToDesktop(file);
                      }
                    }}
                    className="files-browse-grid-download-btn"
                  >
                    <Download size={13} />
                  </button>
                </div>
              ))}
            </div>
          )}
          </>
          )}
        </div>

        {/* Pagination bar */}
        {!isPreviewOpen && pageCount > 0 && (
          <div className={cn(
            'files-browse-pagination',
            isMobile && 'files-browse-pagination-compact',
          )}>
            <div className="files-browse-pagination-page-size">
              <span>{tc('rowsPerPage')}</span>
              <select
                value={pageSize}
                onChange={(e) => changePageSize(Number(e.target.value))}
                className="files-browse-pagination-select"
              >
                {PAGE_SIZE_OPTIONS.map((size) => (
                  <option key={size} value={size}>
                    {size}
                  </option>
                ))}
              </select>
            </div>
            <div className="files-browse-pagination-controls">
              <span className="files-browse-pagination-range">
                {t('range', { start: rangeStart, end: rangeEnd, total: pageCount })}
              </span>
              <div className="files-browse-pagination-nav">
                <button
                  type="button"
                  onClick={() => goToPage(safePage - 1)}
                  disabled={loading || safePage <= 1}
                  className="files-browse-pagination-nav-btn"
                >
                  {tc('previous')}
                </button>
                {!isMobile && (
                  <span className="files-browse-pagination-page-info">
                    {t('page', { page: safePage, total: totalPages })}
                  </span>
                )}
                <button
                  type="button"
                  onClick={() => goToPage(safePage + 1)}
                  disabled={loading || safePage >= totalPages}
                  className="files-browse-pagination-nav-btn"
                >
                  {tc('next')}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

    </div>

      <FilesAddSheet
        open={addSheetOpen}
        onClose={() => setAddSheetOpen(false)}
        onNewFile={() => void handleNewFile()}
        onNewFolder={() => void handleNewFolder()}
        onUpload={() => fileInputRef.current?.click()}
      />
    </>
  );
}
