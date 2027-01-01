'use client';

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Search } from 'lucide-react';
import { cn } from '@/lib/utils';
import { mayLeave } from '@/lib/leave-guard';
import { getWorkspacePath } from '@/components/shell/sidebar/utils';
import { useFeature } from '@/hooks/use-feature';
import { useFeatureEntryPath } from '@/hooks/use-feature-entry-path';
import { getWorkspaceHomePath } from '@/lib/feature-access';
import { TOPNAV_HEIGHT } from '@/lib/shell-columns';
import {
  buildQuickOpenItems,
  conversationUpdatedAtMs,
  filterQuickOpenItems,
  groupQuickOpenItems,
  QUICK_OPEN_EVENT,
  QUICK_OPEN_SECTIONS,
  type QuickOpenItem,
  type QuickOpenSectionId,
} from '@/lib/quick-open';
import { useNavText } from '@/components/shell/nav-registry';
import { useAppsStore } from '@/stores/apps';
import { useFilesStore } from '@/stores/files';
import { filesNavigationQuery } from '@/app/workspace/[workspaceId]/files/lib/files-route';
import { officeCreateKindFromHref, pushOfficeCreate } from '@/components/office/office-create-state';
import { useWorkspaceStore, type SidebarSection } from '@/stores/workspace';
import { useOpensWorkspaceSettings } from '@/hooks/use-workspace-settings-access';

export function QuickOpen() {
  const t = useTranslations('shell.quickOpen');
  const tc = useTranslations('common');
  const navText = useNavText();
  const sectionLabel = (id: QuickOpenSectionId) =>
    id === 'new-document' ? t('newDocument') : id === 'new-presentation' ? t('newPresentation') : navText.label(id);
  const router = useRouter();
  const featureEntryPath = useFeatureEntryPath();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const [mounted, setMounted] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [listBox, setListBox] = useState<{ top: number; left: number; width: number } | null>(null);

  const workspaces = useWorkspaceStore((s) => s.workspaces);
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const conversations = useWorkspaceStore((s) => s.conversations);
  const setCurrentWorkspace = useWorkspaceStore((s) => s.setCurrentWorkspace);
  const setActiveConversation = useWorkspaceStore((s) => s.setActiveConversation);
  const setActivePanelSection = useWorkspaceStore((s) => s.setActivePanelSection);
  const syncWorkspaceConversations = useWorkspaceStore((s) => s.syncWorkspaceConversations);
  const workspace = workspaces.find((w) => w.id === currentWorkspaceId) || null;

  const apps = useAppsStore((s) => s.apps);
  const fetchApps = useAppsStore((s) => s.fetchApps);
  const starredItems = useFilesStore((s) => s.starredItems);
  const setStarredNavigation = useFilesStore((s) => s.setStarredNavigation);
  const setActiveSource = useFilesStore((s) => s.setActiveSource);

  const canMaps = useFeature('maps');
  const canChat = useFeature('chat');
  const canFiles = useFeature('files');
  const canDatasets = useFeature('datasets');
  const canVectors = useFeature('vectors');
  const canAgents = useFeature('agents');
  const canApps = useFeature('apps');
  const canMarketplace = useFeature('marketplace');
  const canSearch = useFeature('search');
  const canOntology = useFeature('ontology');
  const canGraph = useFeature('graph');
  const canCode = useFeature('code');
  const canSlides = useFeature('slides');
  const canDocuments = useFeature('documents');
  const canSettingsWorkspace = useOpensWorkspaceSettings();

  const featureOn: Record<string, boolean> = {
    apps: canApps,
    agents: canAgents,
    files: canFiles,
    chat: canChat,
    search: canSearch,
    maps: canMaps,
    ontology: canOntology,
    graph: canGraph,
    datasets: canDatasets,
    vectors: canVectors,
    slides: canSlides,
    documents: canDocuments,
    code: canCode,
    marketplace: canMarketplace,
    'settings.workspace': canSettingsWorkspace,
  };

  useEffect(() => {
    setMounted(true);
  }, []);

  const close = useCallback(() => {
    setOpen(false);
    setQuery('');
    setActiveIndex(0);
  }, []);

  const openPalette = useCallback(() => {
    setOpen(true);
    setQuery('');
    setActiveIndex(0);
  }, []);

  useLayoutEffect(() => {
    if (!open || !wrapRef.current) {
      setListBox(null);
      return;
    }
    const rect = wrapRef.current.getBoundingClientRect();
    if (rect.width === 0) {
      // Trigger hidden on a narrow topnav (⌘P still opens): centre under the bar.
      const width = Math.min(480, window.innerWidth - 32);
      setListBox({ top: TOPNAV_HEIGHT + 4, left: (window.innerWidth - width) / 2, width });
      return;
    }
    setListBox({ top: rect.bottom + 4, left: rect.left, width: rect.width });
  }, [open]);

  useEffect(() => {
    if (!open) return;
    // Timeout beats the dock button keeping focus after pointerup.
    const id = window.setTimeout(() => inputRef.current?.focus(), 0);
    return () => window.clearTimeout(id);
  }, [open]);

  useEffect(() => {
    if (!open || !currentWorkspaceId) return;
    void fetchApps(currentWorkspaceId);
    void syncWorkspaceConversations(currentWorkspaceId);
  }, [open, currentWorkspaceId, fetchApps, syncWorkspaceConversations]);

  useEffect(() => {
    const onRequest = () => openPalette();
    window.addEventListener(QUICK_OPEN_EVENT, onRequest);
    return () => window.removeEventListener(QUICK_OPEN_EVENT, onRequest);
  }, [openPalette]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (wrapRef.current?.contains(target) || listRef.current?.contains(target)) return;
      close();
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open, close]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (open && e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        close();
        return;
      }
      if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== 'p') return;
      if (e.shiftKey) return;
      e.preventDefault();
      e.stopPropagation();
      if (open) close();
      else openPalette();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, openPalette, close]);

  const catalog = useMemo(() => {
    if (!currentWorkspaceId) return [];
    const sections = QUICK_OPEN_SECTIONS.filter((section) => {
      if (!section.feature) return true;
      return featureOn[section.feature];
    }).map((section) => ({
      id: section.id,
      label: sectionLabel(section.id),
      href: getWorkspacePath(currentWorkspaceId, section.href),
      panel: section.panel,
    }));
    const chats = conversations
      .filter((c) => c.workspaceId === currentWorkspaceId && !c.archived)
      .sort((a, b) => conversationUpdatedAtMs(b.updatedAt) - conversationUpdatedAtMs(a.updatedAt))
      .slice(0, 20)
      .map((c) => ({ id: c.id, title: c.title }));
    const listedApps = apps
      .filter((a) => a.installed && a.url)
      .map((a) => ({ id: a.app_id, name: a.name }));
    const files = starredItems
      .filter((item) => item.workspaceId === currentWorkspaceId)
      .map((item) => ({
        source: item.source,
        path: item.path,
        name: item.name,
        type: item.type,
      }));
    return buildQuickOpenItems({
      workspaceId: currentWorkspaceId,
      workspaces: workspaces.map((w) => ({ id: w.id, name: w.name })),
      sections,
      apps: listedApps,
      chats,
      files,
      text: { current: t('current'), untitledChat: t('untitledChat') },
    });
    // Individual feature flags are listed below; featureOn is derived from them.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    currentWorkspaceId,
    workspaces,
    conversations,
    apps,
    starredItems,
    canMaps,
    canChat,
    canFiles,
    canDatasets,
    canVectors,
    canAgents,
    canApps,
    canMarketplace,
    canSearch,
    canOntology,
    canGraph,
    canCode,
    canSlides,
    canDocuments,
    canSettingsWorkspace,
    // The labels' language.
    t,
  ]);

  const results = useMemo(() => filterQuickOpenItems(catalog, query), [catalog, query]);
  const groups = useMemo(() => groupQuickOpenItems(results), [results]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const node = listRef.current?.querySelector<HTMLElement>(`[data-quick-open-index="${activeIndex}"]`);
    node?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex, open]);

  const goTo = useCallback(
    (item: QuickOpenItem) => {
      if (!currentWorkspaceId) return;
      const action = item.action;
      if (action.kind === 'workspace') {
        if (action.workspaceId !== currentWorkspaceId) {
          setActiveConversation(null);
          setCurrentWorkspace(action.workspaceId);
          router.push(getWorkspaceHomePath(action.workspaceId));
        }
        close();
        return;
      }
      if (action.kind === 'file') {
        // The URL of where it goes (a bare /files would open the default view once it lands).
        const folderPath = action.type === 'folder'
          ? action.path
          : action.path.includes('/')
            ? action.path.substring(0, action.path.lastIndexOf('/'))
            : '';
        const url = filesNavigationQuery(useFilesStore.getState(), { source: action.source, path: folderPath });
        setStarredNavigation({
          source: action.source,
          path: folderPath,
          ...(action.type === 'folder' ? {} : { previewPath: action.path }),
          url,
        });
        setActiveSource(action.source);
        setActivePanelSection('files');
        router.push(`${getWorkspacePath(currentWorkspaceId, '/files')}?${url}`);
        close();
        return;
      }
      if (action.panel === null) setActivePanelSection(null);
      else if (action.panel) setActivePanelSection(action.panel as SidebarSection);
      const createKind = officeCreateKindFromHref(action.href);
      if (createKind) {
        pushOfficeCreate(router, createKind, currentWorkspaceId);
        close();
        return;
      }
      // A feature opens where it was left in this tab, else its top.
      router.push(item.group === 'navigate' ? featureEntryPath(action.href) : action.href);
      close();
    },
    [
      currentWorkspaceId,
      featureEntryPath,
      router,
      setActiveConversation,
      setCurrentWorkspace,
      setActivePanelSection,
      setStarredNavigation,
      setActiveSource,
      close,
    ],
  );
  const run = useCallback(
    (item: QuickOpenItem) => {
      close();
      mayLeave(() => goTo(item));
    },
    [close, goTo],
  );

  const onInputKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      close();
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIndex((i) => Math.min(i + 1, Math.max(results.length - 1, 0)));
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIndex((i) => Math.max(i - 1, 0));
      return;
    }
    if (e.key === 'Enter') {
      e.preventDefault();
      const item = results[activeIndex];
      if (item) run(item);
    }
  };

  const workspaceName = workspace?.name || tc('search');

  return (
    <div ref={wrapRef} className="relative w-full">
      <button
        type="button"
        onClick={() => (open ? close() : openPalette())}
        className="flex h-7 w-full min-w-40 items-center justify-center rounded-md px-2.5 text-sm text-muted-foreground transition-colors hover:bg-muted/70 hover:text-foreground"
        aria-label={open ? t('close') : t('openFor', { workspace: workspaceName })}
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-controls="quick-open-list"
      >
        <span className="min-w-0 truncate text-center">{workspaceName}</span>
      </button>

      {open && mounted
        ? createPortal(
            <div
              id="quick-open-list"
              ref={listRef}
              role="listbox"
              className="fixed z-[260] max-h-[min(28rem,70vh)] overflow-y-auto border border-border bg-background shadow-xl"
              style={{
                top: listBox?.top ?? 56,
                left: listBox?.left ?? 0,
                width: listBox?.width ?? 480,
              }}
            >
              <div className="sticky top-0 z-10 flex items-center gap-2 border-b border-border bg-background px-3 py-2">
                <Search size={14} className="shrink-0 opacity-70 text-muted-foreground" />
                <input
                  ref={inputRef}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  onKeyDown={onInputKeyDown}
                  placeholder={t('searchIn', { workspace: workspaceName })}
                  className="min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none focus-visible:ring-0 placeholder:text-muted-foreground"
                  aria-label={t('searchIn', { workspace: workspaceName })}
                  aria-autocomplete="list"
                  aria-controls="quick-open-list"
                />
              </div>
              {groups.length === 0 ? (
                <p className="px-3 py-6 text-center text-sm text-muted-foreground">
                  {query.trim() ? t('noMatches') : t('empty')}
                </p>
              ) : (
                groups.map((entry) => (
                  <div key={entry.group}>
                    <div className="px-3 pb-1 pt-2 text-micro font-semibold uppercase tracking-wide text-muted-foreground">
                      {t(`groups.${entry.group}`)}
                    </div>
                    {entry.items.map((item) => {
                      const index = results.indexOf(item);
                      const active = index === activeIndex;
                      return (
                        <button
                          key={item.id}
                          type="button"
                          role="option"
                          aria-selected={active}
                          data-quick-open-index={index}
                          onMouseEnter={() => setActiveIndex(index)}
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => run(item)}
                          className={cn(
                            'flex w-full items-center gap-2 px-3 py-1.5 text-start text-sm',
                            active ? 'bg-muted text-foreground' : 'text-foreground/90 hover:bg-muted/70',
                          )}
                        >
                          <span dir="auto" className="min-w-0 flex-1 truncate own-direction">{item.label}</span>
                          {item.hint ? (
                            <span className="shrink-0 text-caption text-muted-foreground">{item.hint}</span>
                          ) : null}
                        </button>
                      );
                    })}
                  </div>
                ))
              )}
            </div>,
            document.body,
          )
        : null}
    </div>
  );
}
