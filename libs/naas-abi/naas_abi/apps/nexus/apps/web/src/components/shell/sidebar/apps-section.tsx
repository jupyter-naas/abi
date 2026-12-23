'use client';

import { useEffect, useMemo, useState, type MouseEvent } from 'react';
import { createPortal } from 'react-dom';
import { useTranslations } from 'next-intl';
import {
  LayoutGrid, ArrowLeft, ExternalLink, Info, KeyRound, Copy, Check, Tag, Search, ChevronRight,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { useWorkspaceStore, OpenAppModule } from '@/stores/workspace';
import { CollapsibleSection } from './collapsible-section';
import { getWorkspacePath } from './utils';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { useAppsStore } from '@/stores/apps';
import { useTenant } from '@/contexts/tenant-context';
import { AppIcon } from '@/app/workspace/[workspaceId]/apps/components/primitives';
import {
  recordToOpenModule, toRecord, toTenantRecord,
  type AppInfo, type AppRecord,
} from '@/app/workspace/[workspaceId]/apps/components/types';
import {
  APPS_FACET_KEYS, APPS_SIDEBAR_LAYOUTS, APPS_SIDEBAR_LAYOUT_KEY, appsFacetOptions,
  filterByFacets, groupAppsByModule, matchesAppsSearch, parseAppsFacets, parseAppsSidebarLayout,
  toggleValue, withAppsFacet, withAppsFacets, type AppsFacetKey, type AppsSidebarLayout,
} from '@/app/workspace/[workspaceId]/apps/lib/apps-facets';
import { SearchPicker } from './search-picker';
import { pastInlineEnd } from '../beside';

const CATEGORY_COLORS: Record<string, string> = {
  application: 'bg-purple-500/10 text-purple-500',
  alpha:       'bg-amber-500/10 text-amber-600',
  ai:          'bg-blue-500/10 text-blue-500',
  core:        'bg-workspace-accent/10 text-workspace-accent',
};

function CopyButton({ value, secret }: { value: string; secret?: boolean }) {
  const t = useTranslations('shell.sidebar.apps');
  const [copied, setCopied] = useState(false);
  const [revealed, setRevealed] = useState(false);
  const handleCopy = () => {
    void navigator.clipboard.writeText(value).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };
  return (
    <div className="flex items-center gap-1 border bg-muted/20 px-2 py-1 rounded">
      <span dir="ltr" className={cn('flex-1 font-mono text-xs truncate', secret && !revealed && 'tracking-widest')}>
        {secret && !revealed ? '••••••••' : value}
      </span>
      {secret && (
        <button onClick={() => setRevealed(v => !v)} className="text-xs text-muted-foreground hover:text-foreground px-1">
          {revealed ? t('conceal') : t('reveal')}
        </button>
      )}
      <button onClick={handleCopy} className="p-0.5 text-muted-foreground hover:text-foreground">
        {copied ? <Check size={11} className="text-emerald-500" /> : <Copy size={11} />}
      </button>
    </div>
  );
}

function MetaRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="space-y-0.5">
      <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className="text-xs text-foreground break-words">{value}</p>
    </div>
  );
}

/** Metadata for one app. Only rendered when the user explicitly asks for it. */
function AppDetailView({ mod, onBack }: { mod: OpenAppModule; onBack: () => void }) {
  const t = useTranslations('shell.sidebar.apps');
  const tc = useTranslations('common');
  return (
    <div className="flex flex-col h-full overflow-y-auto">
      <button
        onClick={onBack}
        className="flex items-center gap-1.5 px-3 py-2.5 text-xs text-muted-foreground hover:text-foreground transition-colors border-b border-border/50"
      >
        <ArrowLeft size={12} />
        <span>{t('allApps')}</span>
      </button>

      {/* Avatar + name */}
      <div className="flex flex-col items-center gap-2 px-4 py-5 border-b border-border/50 text-center">
        <AppIcon
          record={{ avatarUrl: mod.logo_url, iconEmoji: mod.icon_emoji ?? null, name: mod.name }}
          size="lg"
        />
        <div>
          <p className="font-semibold text-sm leading-tight">{mod.name}</p>
          <span className={cn('mt-1 inline-block px-2 py-0.5 text-xs font-medium rounded', CATEGORY_COLORS[mod.category] ?? 'bg-muted text-muted-foreground')}>
            <Tag size={9} className="me-1 inline" />{mod.category}
          </span>
        </div>
      </div>

      <div className="p-3 space-y-4">
        {/* About */}
        {mod.description && (
          <div className="space-y-1">
            <p className="flex items-center gap-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              <Info size={10} /> {t('about')}
            </p>
            <p dir="auto" className="text-xs text-muted-foreground leading-relaxed own-direction">{mod.description}</p>
          </div>
        )}

        {/* Demo credentials */}
        {(mod.demo_login || mod.demo_password) && (
          <div className="border border-workspace-accent/20 bg-workspace-accent/5 p-2.5 space-y-2 rounded">
            <p className="flex items-center gap-1 text-xs font-semibold uppercase tracking-wide text-workspace-accent">
              <KeyRound size={10} /> {t('demoAccess')}
            </p>
            {mod.demo_login && (
              <div className="space-y-0.5">
                <p className="text-xs text-muted-foreground">{t('login')}</p>
                <CopyButton value={mod.demo_login} />
              </div>
            )}
            {mod.demo_password && (
              <div className="space-y-0.5">
                <p className="text-xs text-muted-foreground">{t('password')}</p>
                <CopyButton value={mod.demo_password} secret />
              </div>
            )}
          </div>
        )}

        {/* Meta */}
        {mod.module_name && <MetaRow label={tc('module')} value={mod.module_name} />}
        {mod.maintainer && <MetaRow label={t('meta.maintainer')} value={mod.maintainer} />}
        {mod.author && <MetaRow label={t('meta.author')} value={mod.author} />}
        {mod.tier && <MetaRow label={tc('tier')} value={mod.tier} />}
        {mod.version && <MetaRow label={tc('version')} value={mod.version} />}
        {mod.license && <MetaRow label={tc('license')} value={mod.license} />}
        {mod.keywords && mod.keywords.length > 0 && (
          <MetaRow label={t('meta.keywords')} value={mod.keywords.join(', ')} />
        )}
        {mod.module_path && (
          <div className="space-y-0.5">
            <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{t('meta.modulePath')}</p>
            <p dir="ltr" className="break-all font-mono text-xs text-muted-foreground">{mod.module_path}</p>
          </div>
        )}

        {/* Open in new tab */}
        {mod.app_url && (
          <a
            href={mod.app_url}
            target="_blank"
            rel="noopener noreferrer"
            className="flex w-full items-center justify-center gap-1.5 py-2 text-xs font-semibold bg-workspace-accent text-white hover:bg-workspace-accent/90 transition-colors rounded"
          >
            <ExternalLink size={12} /> {tc('openInNewTab')}
          </a>
        )}
      </div>
    </div>
  );
}

export function AppsSection({ collapsed, detailOnly }: { collapsed: boolean; detailOnly?: boolean }) {
  const t = useTranslations('shell.sidebar.apps');
  const tCommon = useTranslations('common');
  const tApps = useTranslations('apps.facets');
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const openAppModule = useWorkspaceStore((s) => s.openAppModule);
  const setOpenAppModule = useWorkspaceStore((s) => s.setOpenAppModule);
  const appDetailOpen = useWorkspaceStore((s) => s.appDetailOpen);
  const setAppDetailOpen = useWorkspaceStore((s) => s.setAppDetailOpen);
  const tenant = useTenant();
  const basePath = getWorkspacePath(currentWorkspaceId, '/apps');
  const pathname = usePathname();
  const isOnApps = pathname?.includes('/apps');
  const router = useRouter();
  const searchParams = useSearchParams();
  // Category and module pickers (#1661): in the URL, so the gallery follows them.
  const facets = useMemo(() => parseAppsFacets(isOnApps ? searchParams : null), [isOnApps, searchParams]);
  const [query, setQuery] = useState('');
  // A–Z or grouped by module (#1663), remembered per browser.
  const [layout, setLayout] = useState<AppsSidebarLayout>('alphabetical');
  const [closedGroups, setClosedGroups] = useState<Set<string>>(() => new Set());
  useEffect(() => {
    try {
      setLayout(parseAppsSidebarLayout(localStorage.getItem(APPS_SIDEBAR_LAYOUT_KEY)));
    } catch {
      // localStorage unavailable: A–Z
    }
  }, []);
  const chooseLayout = (value: AppsSidebarLayout) => {
    setLayout(value);
    try {
      localStorage.setItem(APPS_SIDEBAR_LAYOUT_KEY, value);
    } catch {
      // localStorage unavailable: the choice lasts until reload
    }
  };
  const toggleGroup = (key: string) =>
    setClosedGroups((closed) => {
      const next = new Set(closed);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  // The workspace's apps, shared with the page: the list held shows at once.
  const listedFor = useAppsStore((s) => s.workspaceId);
  const listed = useAppsStore((s) => s.apps);
  const listLoading = useAppsStore((s) => s.loading);
  const fetchApps = useAppsStore((s) => s.fetchApps);
  const current = !!currentWorkspaceId && listedFor === currentWorkspaceId;
  const apps = useMemo<AppRecord[]>(
    () => (current ? listed.filter((a) => a.installed && a.url).map((a) => toRecord(a as AppInfo)) : []),
    [current, listed],
  );
  const panelLoading = !!currentWorkspaceId && (!current || listLoading);
  const [tooltip, setTooltip] = useState<{
    name: string;
    description: string;
    position: { top: number; start: number };
  } | null>(null);

  const showTooltip = (
    event: MouseEvent<HTMLElement>,
    name: string,
    description: string,
  ) => {
    const rect = event.currentTarget.getBoundingClientRect();
    setTooltip({
      name,
      description,
      position: { top: rect.top, start: pastInlineEnd(event.currentTarget, 8, rect) },
    });
  };
  const hideTooltip = () => setTooltip(null);

  useEffect(() => {
    if (currentWorkspaceId) void fetchApps(currentWorkspaceId);
  }, [currentWorkspaceId, fetchApps]);

  // One flat, alphabetical list of every app the workspace can open. Splitting
  // by module (or any other property) is a grouping choice made in the page.
  const records = useMemo(
    () =>
      [...apps, ...tenant.apps.map(toTenantRecord)].sort((a, b) =>
        a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }),
      ),
    [apps, tenant.apps],
  );

  const facetOptions = useMemo(
    () => appsFacetOptions(records, facets, (count) => tApps('appCount', { count })),
    [records, facets, tApps],
  );
  const shown = useMemo(
    () => filterByFacets(records, facets).filter((record) => matchesAppsSearch(record, query)),
    [records, facets, query],
  );

  /** Sets one picker in the URL: on the Apps page it stays there, elsewhere it opens it. */
  const setFacet = (key: AppsFacetKey, values: string[]) => {
    const next = withAppsFacet(isOnApps ? searchParams?.toString() ?? '' : '', key, values);
    const href = next ? `${basePath}?${next}` : basePath;
    if (isOnApps) router.replace(href, { scroll: false });
    else router.push(href);
  };

  const activeAppUrl = openAppModule?.app_url ?? null;

  const openDetail = (record: AppRecord) => {
    setOpenAppModule(recordToOpenModule(record));
    setAppDetailOpen(true);
    hideTooltip();
  };

  const tooltipPortal = tooltip && typeof document !== 'undefined' && createPortal(
    <div
      className="fixed z-[100] max-w-xs rounded-md border border-border bg-popover px-3 py-2 text-sm shadow-lg animate-in fade-in-0 zoom-in-95 duration-100 pointer-events-none"
      style={{ top: tooltip.position.top, insetInlineStart: tooltip.position.start }}
    >
      <p className="font-medium">{tooltip.name}</p>
      {tooltip.description && (
        <p dir="auto" className="text-xs text-muted-foreground own-direction">{tooltip.description}</p>
      )}
    </div>,
    document.body,
  );

  const renderLink = (record: AppRecord) => {
    const isActive = activeAppUrl === record.url;
    return (
      <div
        key={record.id}
        className={cn(
          'group flex w-full items-center rounded-md transition-colors',
          isActive ? 'bg-muted text-foreground' : 'text-muted-foreground hover:bg-muted hover:text-foreground',
        )}
      >
        <Link
          href={`${basePath}?open=${encodeURIComponent(record.id)}`}
          onClick={() => setOpenAppModule(recordToOpenModule(record))}
          onMouseEnter={(e) => showTooltip(e, record.name, record.description || record.module)}
          onMouseLeave={hideTooltip}
          className={cn('flex min-w-0 flex-1 items-center gap-1 px-2 py-1.5 apps-sidebar-list-row', isActive && 'font-medium')}
        >
          <AppIcon record={record} size="sm" />
          <span dir="auto" className="truncate own-direction">{record.name}</span>
        </Link>
        <button
          onClick={() => openDetail(record)}
          title={t('appDetails')}
          className="me-1 flex h-6 w-6 flex-shrink-0 items-center justify-center rounded text-muted-foreground opacity-0 transition-opacity hover:text-foreground focus:opacity-100 group-hover:opacity-100"
        >
          <Info size={12} />
        </button>
      </div>
    );
  };
  const appLinks = (detailOnly ? shown : records).map(renderLink);
  const moduleGroups = detailOnly && layout === 'modules' ? groupAppsByModule(shown, tApps('external')) : [];

  // In detailOnly mode (SectionPanel), show the full dual-mode panel
  if (detailOnly) {
    if (panelLoading) {
      return (
        <div className="space-y-1 px-2 py-1">
          {[1, 2].map((i) => (
            <div key={i} className="h-7 w-full animate-pulse rounded-md bg-muted" />
          ))}
        </div>
      );
    }

    // Metadata is opt-in: opening an app leaves this panel on the app list.
    if (appDetailOpen && openAppModule) {
      return <AppDetailView mod={openAppModule} onBack={() => setAppDetailOpen(false)} />;
    }

    return (
      <div className="space-y-0.5">
        <Link
          href={withAppsFacets(basePath, facets)}
          aria-current={isOnApps && !openAppModule ? 'page' : undefined}
          className="shell-sidebar-home"
        >
          <LayoutGrid size={14} aria-hidden="true" />
          <span>{t('allApps')}</span>
        </Link>
        <div className="shell-sidebar-home-gutter space-y-2 pb-2 pt-1">
          <div className="search-picker-stack">
            {APPS_FACET_KEYS.map((key) => (
              <SearchPicker
                key={`${key}:${currentWorkspaceId}`}
                items={facetOptions[key]}
                value={facets[key]}
                onToggle={(value) => setFacet(key, toggleValue(facets[key], value))}
                onClear={() => setFacet(key, [])}
                loading={false}
                error={null}
                label={
                  facets[key].length === 0
                    ? t(`facets.${key}.all`)
                    : facets[key].length > 1
                      ? t(`facets.${key}.count`, { count: facets[key].length })
                      : (facetOptions[key].find((o) => o.value === facets[key][0])?.label ?? facets[key][0])
                }
                allLabel={t(`facets.${key}.all`)}
                noun={t(`facets.${key}.noun`)}
              />
            ))}
          </div>
          <label className="relative block">
            <Search size={13} className="absolute start-2 top-2.5 text-muted-foreground" aria-hidden="true" />
            <input
              aria-label={t('searchLabel')}
              placeholder={t('searchPlaceholder')}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              className="w-full rounded-md border bg-background py-2 ps-7 pe-2 text-xs"
            />
          </label>
          <div className="flex flex-wrap gap-1" aria-label={t('sidebarView')}>
            {APPS_SIDEBAR_LAYOUTS.map(({ value }) => (
              <button
                key={value}
                type="button"
                aria-pressed={layout === value}
                onClick={() => chooseLayout(value)}
                className={cn(
                  'rounded-md px-2 py-1 text-xs',
                  layout === value ? 'bg-workspace-accent-10 text-workspace-accent' : 'text-muted-foreground hover:bg-muted',
                )}
              >
                {t(`layouts.${value}`)}
              </button>
            ))}
          </div>
        </div>
        {shown.length === 0 && records.length > 0 && (
          <p className="px-3 py-1 text-xs text-muted-foreground">{t('noMatches')}</p>
        )}
        {layout === 'modules'
          ? moduleGroups.map((group) => {
              const open = !closedGroups.has(group.key);
              return (
                <div key={group.key}>
                  <button
                    type="button"
                    aria-expanded={open}
                    onClick={() => toggleGroup(group.key)}
                    title={group.title}
                    className="flex w-full min-w-0 items-center gap-1.5 rounded-md px-2 py-1 text-start text-xs font-medium text-muted-foreground hover:bg-muted"
                  >
                    <ChevronRight size={12} className={cn('shrink-0', open && 'rotate-90')} aria-hidden="true" />
                    <span dir="auto" className="min-w-0 truncate own-direction">{group.label}</span>
                    <span className="ms-auto shrink-0">{group.records.length}</span>
                  </button>
                  {open && <div className="space-y-0.5 ps-2">{group.records.map(renderLink)}</div>}
                </div>
              );
            })
          : appLinks}
        {tooltipPortal}
      </div>
    );
  }

  // Full sidebar (non-panel) mode
  return (
    <CollapsibleSection
      id="apps"
      icon={<LayoutGrid size={18} />}
      label={tCommon('apps')}
      description={t('description')}
      href={basePath}
      collapsed={collapsed}
    >
      {appLinks}
      {tooltipPortal}
    </CollapsibleSection>
  );
}
