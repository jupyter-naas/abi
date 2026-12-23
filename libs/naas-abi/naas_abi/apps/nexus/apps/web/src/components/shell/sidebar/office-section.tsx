'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useParams, usePathname, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { ChevronRight, FolderTree, Search } from 'lucide-react';
import { useText, type Message } from '@/i18n/message';
import type { OfficeKind } from '@/components/office/office-kinds';
import { withOfficeListRetry } from '@/lib/office-list-retry';
import { peekOfficeProjects, readOfficeProjects } from '@/lib/office-lists';
import { authFetch } from '@/stores/auth';
import '@/app/workspace/[workspaceId]/chat/components/chat-components.css';
import { CollapsibleSection } from './collapsible-section';
import { SidebarToolbar, SidebarToolbarButton } from './sidebar-toolbar';
import {
  buildOfficeTree,
  filterOfficeItems,
  initialExpandedItems,
  isOfficeGalleryPath,
  type OfficeProjectTree,
} from './office-tree';
import { OfficeAllRow, OfficeTreeView, type OfficeTreeViewProps } from './office-tree-view';
import { getWorkspacePath } from './utils';

/** The selection and view fields every office store carries. */
export type OfficeSidebarState<V extends string> = {
  selectedSlug: string | null;
  selectedTitle: string | null;
  sidebarView: V;
  setSelectedSlug: (slug: string | null) => void;
  setSelectedTitle: (title: string | null) => void;
  setSidebarView: (view: V) => void;
};

type Project = { slug: string; title: string; archived?: boolean };

export type OfficeSectionConfig<V extends string> = {
  kind: OfficeKind;
  useStore: <U>(selector: (state: OfficeSidebarState<V>) => U) => U;
  /** Window event the kind dispatches when Abi or another client writes an item. */
  updatedEvent: string;
  /** The sidebar's two views: the file tree, and the open item's parts (catalog messages). */
  views: {
    tree: { id: V; label: Message };
    detail: { id: V; label: Message; icon: ReactNode; loading: Message; empty: Message };
  };
  /** Section title and its hover description. */
  label: Message;
  description: Message;
  /** The search field's accessible name and placeholder. */
  search: { label: Message; placeholder: Message };
  patch: (workspaceId: string, slug: string, patch: { title?: string; archived?: boolean }) => Promise<unknown>;
  openAgentPane: (opts: { slug: string; title: string }) => void;
  /**
   * List recovery (Documents first): retry the list on 5xx/429, refetch on focus and
   * online, clear it on navigation, and take a new title straight from the update event.
   */
  recoverList?: boolean;
};

/** Empty-line copy of the detail view: never claims to load when nothing is open. */
export function officeDetailEmptyCopy(
  detail: { loading: Message; empty: Message },
  hasOpenSession: boolean,
): Message {
  return hasOpenSession ? detail.loading : detail.empty;
}

function toggle(list: string[], value: string): string[] {
  return list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
}

/** The error `withOfficeListRetry` retries on ("failed (5…", 429): read by code, never shown. */
const retryMarker = (status: number) => `Failed (${status})`;

/** Read JSON for a sidebar list; with recovery, 5xx/429 throw so the retry runs. */
async function fetchList<T>(read: () => Promise<Response>, recover: boolean): Promise<T | null> {
  const run = async () => {
    const res = await read();
    if (!res.ok) {
      if (recover && (res.status >= 500 || res.status === 429)) throw new Error(retryMarker(res.status));
      return null;
    }
    return (await res.json()) as T;
  };
  return recover ? withOfficeListRetry(run) : run();
}

/**
 * Documents, Sheets or Slides sidebar: Ontology-style view toolbar, then the file
 * tree or the open item's parts (outline, filmstrip). Templates hang off the New
 * caret on the tree view.
 */
export function OfficeSection<V extends string>({
  config,
  collapsed,
  detailOnly,
  phoneList = false,
  hasOpenSession,
  renderDetail,
}: {
  config: OfficeSectionConfig<V>;
  collapsed: boolean;
  detailOnly?: boolean;
  /** A phone's list screen: the search and the items, each opening its page (no gallery row,
   *  no views, no files to unfold). */
  phoneList?: boolean;
  /** An item is open in the pane (its outline or filmstrip may still be loading). */
  hasOpenSession: boolean;
  /** The detail view's content, or null while there is nothing to show. */
  renderDetail: () => ReactNode;
}) {
  const { kind, useStore, views, recoverList = false } = config;
  const t = useTranslations('shell.sidebar.office');
  const tKinds = useTranslations('documents.office.kinds');
  const text = useText();
  const router = useRouter();
  const pathname = usePathname();
  const params = useParams();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const routeSlug = typeof params?.slug === 'string' ? params.slug : '';
  const base = getWorkspacePath(workspaceId, `/${kind.id}`);
  // The items held for the workspace show at once; `fetchProjects` refreshes them when old.
  const [projects, setProjects] = useState<Project[]>(() => peekOfficeProjects<Project>(kind.id, workspaceId)?.data ?? []);
  /** The workspace the items shown belong to. */
  const listedFor = useRef(workspaceId);
  const [trees, setTrees] = useState<Record<string, OfficeProjectTree>>({});
  const [rootExpanded, setRootExpanded] = useState(true);
  const [expandedItems, setExpandedItems] = useState<string[]>([]);
  const [expandedDirs, setExpandedDirs] = useState<string[]>([]);
  const [actionError, setActionError] = useState<string | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  const [renamingSlug, setRenamingSlug] = useState<string | null>(null);
  const selectedSlug = useStore((s) => s.selectedSlug);
  const selectedTitle = useStore((s) => s.selectedTitle);
  const setSelectedSlug = useStore((s) => s.setSelectedSlug);
  const setSelectedTitle = useStore((s) => s.setSelectedTitle);
  const sidebarView = useStore((s) => s.sidebarView);
  const setSidebarView = useStore((s) => s.setSidebarView);

  const openSlug = routeSlug || selectedSlug;
  const query = `workspace_id=${encodeURIComponent(workspaceId)}`;

  const fetchProjects = useCallback(async () => {
    if (!workspaceId) return;
    const held = peekOfficeProjects<Project>(kind.id, workspaceId);
    if (held) {
      setProjects(held.data);
      listedFor.current = workspaceId;
      if (held.fresh) return;
    } else if (listedFor.current !== workspaceId) {
      // Another workspace's items are never shown while this one's are read.
      setProjects([]);
    }
    try {
      const rows = await fetchList<Project[]>(() => readOfficeProjects(kind.id, workspaceId), recoverList);
      if (rows) {
        setProjects(rows);
        listedFor.current = workspaceId;
      }
    } catch {
      // Recovery retries on focus / online / next navigation.
    }
  }, [workspaceId, kind.id, recoverList]);

  /** An item's own files, fetched when its folder opens. */
  const fetchTree = useCallback(
    async (slug: string) => {
      if (!workspaceId || !slug) return;
      try {
        const res = await authFetch(`/api/${kind.id}/projects/${encodeURIComponent(slug)}/tree?${query}`);
        if (!res.ok) return;
        const body = (await res.json()) as OfficeProjectTree;
        setTrees((current) => ({ ...current, [slug]: body }));
      } catch {
        // ignore
      }
    },
    [workspaceId, kind.id, query],
  );

  useEffect(() => {
    // A navigation reads the items through the cache (from memory while fresh). With
    // recovery, a list that is no longer held (a failure, a change) is not left shown.
    if (recoverList && !peekOfficeProjects(kind.id, workspaceId)) setProjects([]);
    void fetchProjects();
  }, [fetchProjects, pathname, recoverList, kind.id, workspaceId]);

  useEffect(() => {
    if (!recoverList) return;
    const refresh = () => {
      void fetchProjects();
    };
    window.addEventListener('focus', refresh);
    window.addEventListener('online', refresh);
    return () => {
      window.removeEventListener('focus', refresh);
      window.removeEventListener('online', refresh);
    };
  }, [fetchProjects, recoverList]);

  // Abi names a still-untitled item on its first write, so the tree label has to
  // come back from the server instead of waiting for the next navigation. The same
  // write can add a file, so the open item's tree is refetched too.
  useEffect(() => {
    const onUpdated = (event: Event) => {
      const detail = (event as CustomEvent<{ slug?: string; title?: string }>).detail;
      const slug = detail?.slug || openSlug || '';
      const title = recoverList ? (detail?.title || '').trim() : '';
      if (title && slug) {
        setProjects((current) => current.map((row) => (row.slug === slug ? { ...row, title } : row)));
        if (selectedSlug === slug || openSlug === slug) setSelectedTitle(title);
      }
      void fetchProjects();
      // A phone's list shows no files.
      if (slug && !phoneList) void fetchTree(slug);
    };
    window.addEventListener(config.updatedEvent, onUpdated);
    return () => window.removeEventListener(config.updatedEvent, onUpdated);
  }, [config.updatedEvent, fetchProjects, fetchTree, openSlug, selectedSlug, setSelectedTitle, recoverList, phoneList]);

  useEffect(() => {
    if (routeSlug) setSelectedSlug(routeSlug);
  }, [routeSlug, setSelectedSlug]);

  // The item being edited starts open, the way an editor reveals the file it has loaded.
  useEffect(() => {
    if (!openSlug || phoneList) return;
    setExpandedItems((current) =>
      current.includes(openSlug) ? current : [...current, ...initialExpandedItems(openSlug)],
    );
  }, [openSlug, phoneList]);

  useEffect(() => {
    for (const slug of expandedItems) {
      if (!trees[slug]) void fetchTree(slug);
    }
  }, [expandedItems, trees, fetchTree]);

  const { active, archived } = useMemo(() => {
    const listed = projects.filter((project) => project?.slug);
    return {
      active: listed.filter((project) => !project.archived),
      archived: listed.filter((project) => project.archived),
    };
  }, [projects]);
  // On the gallery ("All slides") no item is the page: the last one opened keeps no highlight.
  const treeSlug = isOfficeGalleryPath(pathname, base) ? null : openSlug;
  const openIsArchived = Boolean(treeSlug && archived.some((row) => row.slug === treeSlug));

  const items = useMemo(
    () =>
      buildOfficeTree(kind, active, {
        workspaceId,
        openSlug: openIsArchived ? null : treeSlug,
        openTitle: openIsArchived ? null : selectedTitle,
        trees,
      }),
    [kind, active, workspaceId, treeSlug, openIsArchived, selectedTitle, trees],
  );

  const archivedItems = useMemo(
    () =>
      buildOfficeTree(kind, archived, {
        workspaceId,
        openSlug: openIsArchived ? treeSlug : null,
        openTitle: openIsArchived ? selectedTitle : null,
        trees,
      }),
    [kind, archived, workspaceId, treeSlug, openIsArchived, selectedTitle, trees],
  );
  // The search under "All slides": the decks (and archived ones) whose title holds it.
  const [search, setSearch] = useState('');
  const shownItems = useMemo(() => filterOfficeItems(items, search), [items, search]);
  const shownArchived = useMemo(() => filterOfficeItems(archivedItems, search), [archivedItems, search]);

  const patchProject = useCallback(
    async (slug: string, patch: { title?: string; archived?: boolean }) => {
      setProjects((current) => current.map((row) => (row.slug === slug ? { ...row, ...patch } : row)));
      if (patch.title && selectedSlug === slug) setSelectedTitle(patch.title);
      try {
        await config.patch(workspaceId, slug, patch);
      } catch (e) {
        setActionError((e as Error).message);
        void fetchProjects();
      }
    },
    [config, workspaceId, selectedSlug, setSelectedTitle, fetchProjects],
  );

  const treeProps: Omit<OfficeTreeViewProps, 'items' | 'rootExpanded' | 'onToggleRoot' | 'onArchive'> = {
    kind,
    rootHref: base,
    currentPath: pathname,
    expandedItems,
    onToggleItem: (slug) => setExpandedItems((current) => toggle(current, slug)),
    expandedDirs,
    onToggleDir: (path) => setExpandedDirs((current) => toggle(current, path)),
    onOpenItem: (item) => {
      setSelectedSlug(item.slug);
      setSelectedTitle(item.label);
      config.openAgentPane({ slug: item.slug, title: item.label });
    },
    renamingSlug,
    onStartRename: (slug) => setRenamingSlug(slug),
    onRename: (slug, title) => {
      void patchProject(slug, { title });
      setRenamingSlug(null);
    },
    onCancelRename: () => setRenamingSlug(null),
  };

  const SectionIcon = kind.icon;
  const prefix = kind.testIdPrefix;
  // A phone lists the items: an item's parts are its page's.
  const showsDetail = !phoneList && sidebarView === views.detail.id;
  const detail = showsDetail ? renderDetail() : null;

  return (
    <CollapsibleSection
      id={kind.id}
      icon={<SectionIcon size={18} />}
      label={text(config.label)}
      description={text(config.description)}
      href={base}
      collapsed={collapsed}
      detailOnly={detailOnly}
    >
      {/* "All slides" first, in either view (New is the page's: it opens the template chooser). */}
      {actionError ? <p className="px-2 pb-1 text-xs text-red-600">{actionError}</p> : null}
      {phoneList ? null : <OfficeAllRow kind={kind} rootHref={base} currentPath={pathname} />}
      {/* Under "All slides", as under the other panels' Dashboard: the search and the view
          buttons 8px apart, 4px above, 8px below. */}
      <div className="shell-sidebar-home-gutter space-y-2 pb-2 pt-1">
      <label className="relative block">
        <Search size={13} className="absolute start-2 top-2.5 text-muted-foreground" aria-hidden="true" />
        <input
          aria-label={text(config.search.label)}
          placeholder={text(config.search.placeholder)}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          data-testid={`${prefix}-sidebar-search`}
          className="w-full rounded-md border bg-background py-2 ps-7 pe-2 text-xs"
        />
      </label>
      {phoneList ? null : (
      <div data-testid={`${prefix}-sidebar-views`}>
        <SidebarToolbar className="px-0 pb-0">
          {[
            { ...views.tree, icon: <FolderTree size={14} /> },
            views.detail,
          ].map((view) => (
            <SidebarToolbarButton
              key={view.id}
              icon={view.icon}
              label={text(view.label)}
              active={sidebarView === view.id}
              pressed={sidebarView === view.id}
              testId={`${prefix}-sidebar-view-${view.id}`}
              onClick={() => setSidebarView(view.id)}
            />
          ))}
        </SidebarToolbar>
      </div>
      )}
      </div>

      {showsDetail ? (
        detail ?? (
          <p className="px-3 py-4 text-xs text-muted-foreground" data-testid={`${kind.id}-${views.detail.id}-empty`}>
            {text(officeDetailEmptyCopy(views.detail, hasOpenSession))}
          </p>
        )
      ) : (
        <>
          <OfficeTreeView
            {...treeProps}
            items={shownItems}
            rootExpanded={rootExpanded || search.trim() !== ''}
            onToggleRoot={() => setRootExpanded((open) => !open)}
            hideAllRow
            flat={phoneList}
            onArchive={(slug) => void patchProject(slug, { archived: true })}
          />

          {archived.length > 0 ? (
            <div className="chat-section-group">
              <button
                type="button"
                data-testid={`${prefix}-archived-toggle`}
                onClick={() => setShowArchived((open) => !open)}
                className="chat-section-show-more"
              >
                <ChevronRight
                  size={12}
                  className={`chat-section-show-more-chevron${showArchived ? ' is-expanded' : ''}`}
                />
                <span>{t('archived')}</span>
              </button>
              {showArchived ? (
                <OfficeTreeView
                  {...treeProps}
                  items={shownArchived}
                  rootExpanded
                  onToggleRoot={() => {}}
                  hideRoot
                  flat={phoneList}
                  emptyLabel={tKinds(`${kind.id}.archivedEmpty`)}
                  onArchive={(slug) => void patchProject(slug, { archived: false })}
                />
              ) : null}
            </div>
          ) : null}
        </>
      )}
    </CollapsibleSection>
  );
}
