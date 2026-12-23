'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams, useRouter, useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { useNavText } from '@/components/shell/nav-registry';
import { errorText, msg, useText, UserError, type Text } from '@/i18n/message';
import { PageHeader } from '@/components/ui/page-header';
import { appsPath } from './lib/apps-route';
import {
  AppWindow, ExternalLink, RefreshCw, AlertTriangle, Info,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { appIframeSandbox, applyDevAppUrl, isBundledAppHtmlUrl, portalPagesSsoEmbedUrl, remoteAppGrantUrl, remoteAppParts, resolveAppEmbedUrl, resolveAppExternalUrl, portalSsoTokenRequest, withAppHtmlAccessToken, withPagesSsoToken, withRemoteAppWorkspace, remoteGrantRenewDelayMs } from '@/lib/app-html';
import { getApiUrl, getDevAppUrlOverrides, getEnvironment } from '@/lib/config';
import { authFetch } from '@/stores/auth';
import { useAppsStore } from '@/stores/apps';
import { useTenant } from '@/contexts/tenant-context';
import { useWorkspaceStore } from '@/stores/workspace';
import { usePublishFeatureResource } from '@/stores/feature-pane';
import { usePrompt } from '@/components/ui/dialogs';
import { useDocumentTitleDetail } from '@/contexts/tenant-context';
import { appEditorPath, appProjectsApi, appProjectsErrorText, type AppProject } from '@/lib/app-projects';
import { AppsMenuBar } from '@/components/apps-builder/apps-menu-bar';
import type { MenuEntry } from '@/components/ui/menu';
import { ViewBar } from './components/view-bar';
import { parseAppsFacets, withAppsFacets } from './lib/apps-facets';
import { visibleAppCount, visibleAppGroups } from './lib/apps-count';
import { useAppsSchema } from './components/use-apps-schema';
import { DatabaseBody } from './components/views';
import { useAppViews } from './components/use-app-views';
import {
  recordToOpenModule, toRecord, toTenantRecord,
  type AppInfo, type AppRecord,
} from './components/types';

// Editing an app (duplicate a module app into an app project, then open the
// Apps editor) is off while the project workflow is being reworked. The menu
// still shows, greyed: the bar keeps its shape and the feature stays visible
// as something that is coming back. Flip this on to make it live again.
const APP_EDIT_ENABLED = false;

// ---------------------------------------------------------------------------
// Embed view
// ---------------------------------------------------------------------------

function EmbedView({
  record,
  records,
  projects,
  onBack,
  onNewApp,
  onEdit,
  onOpenProject,
}: {
  record: AppRecord;
  /** Every app in the workspace: the Edit menu picks its target from here. */
  records: AppRecord[];
  projects: AppProject[];
  onBack: () => void;
  onNewApp: () => void;
  /** Module apps only: duplicate into an app project and open the editor. */
  onEdit?: (target: AppRecord) => void;
  onOpenProject: (project: AppProject) => void;
}) {
  const url = record.url;
  const workspaceId = (useParams().workspaceId as string | undefined) ?? '';
  // Local `next dev` can frame a Vite origin while the manifest keeps the public URL.
  const catalogUrl = applyDevAppUrl(record.id, url, {
    env: getEnvironment(),
    overrides: getDevAppUrlOverrides(),
  });
  const baseEmbedUrl = useMemo(() => {
    const resolved = resolveAppEmbedUrl(catalogUrl);
    if (portalSsoTokenRequest(record.id, resolved, workspaceId)) {
      return portalPagesSsoEmbedUrl(resolved);
    }
    return resolved;
  }, [catalogUrl, record.id, workspaceId]);
  const [embedUrl, setEmbedUrl] = useState<string | null>(
    isBundledAppHtmlUrl(catalogUrl) ? null : baseEmbedUrl,
  );
  const [embedError, setEmbedError] = useState<Text | null>(null);
  const t = useTranslations('apps.embed');
  const tc = useTranslations('common');
  const tShell = useTranslations('shell.sidebar.apps');
  const text = useText();
  const [blocked, setBlocked] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const ssoChildMinting = useRef(false);
  const ssoChildMintAt = useRef(0);
  const { activePanelSection, setActivePanelSection, appDetailOpen, setAppDetailOpen } =
    useWorkspaceStore();

  // Portal login without ?sso=: child asks for a token; deliver in-frame (no iframe remount).
  useEffect(() => {
    let portalOrigin: string | null = null;
    try {
      portalOrigin = new URL(baseEmbedUrl).origin;
    } catch {
      return undefined;
    }
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== portalOrigin) return;
      const data = event.data as { type?: string };
      if (data?.type !== 'nexus:pages-sso-request') return;
      const now = Date.now();
      if (ssoChildMinting.current || now - ssoChildMintAt.current < 2500) return;
      const ssoRequest = portalSsoTokenRequest(record.id, baseEmbedUrl, workspaceId);
      if (!ssoRequest) return;
      ssoChildMinting.current = true;
      (async () => {
        try {
          const res = await authFetch('/api/apps/sso-token', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(ssoRequest),
          });
          if (!res.ok) return;
          const body = (await res.json()) as { token?: string };
          const minted = String(body.token || '').trim();
          if (!minted) return;
          const framed = withPagesSsoToken(baseEmbedUrl, minted);
          setEmbedUrl((prev) => (prev?.includes('sso=') ? prev : framed));
          iframeRef.current?.contentWindow?.postMessage(
            { type: 'nexus:pages-sso-token', version: 1, token: minted },
            portalOrigin,
          );
        } catch {
          /* child keeps OTP form */
        } finally {
          ssoChildMinting.current = false;
          ssoChildMintAt.current = Date.now();
        }
      })();
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [baseEmbedUrl, workspaceId, record.id]);

  useEffect(() => {
    let cancelled = false;
    setEmbedError(null);

    if (!isBundledAppHtmlUrl(catalogUrl)) {
      // The proof is for the origin actually framed. OpenApp on this app is enough.
      const ssoRequest = portalSsoTokenRequest(record.id, baseEmbedUrl, workspaceId);
      if (!ssoRequest) {
        setEmbedUrl(baseEmbedUrl);
        return () => {
          cancelled = true;
        };
      }
      setEmbedUrl(null);
      (async () => {
        try {
          const res = await authFetch('/api/apps/sso-token', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(ssoRequest),
          });
          if (!res.ok) {
            if (!cancelled) setEmbedUrl(baseEmbedUrl);
            return;
          }
          const data = (await res.json()) as { token?: string };
          const token = String(data.token || '').trim();
          if (!cancelled) {
            setEmbedUrl(token ? withPagesSsoToken(baseEmbedUrl, token) : baseEmbedUrl);
          }
        } catch {
          if (!cancelled) setEmbedUrl(baseEmbedUrl);
        }
      })();
      return () => {
        cancelled = true;
      };
    }

    setEmbedUrl(null);
    const remote = remoteAppParts(url);
    if (remote) {
      // A remote module's app runs from the API origin under a grant, sandboxed,
      // in this workspace. The grant lasts hours (a logout ends it sooner): the
      // app is opened again under a fresh one shortly before it expires.
      let renew: ReturnType<typeof setTimeout> | undefined;
      (async () => {
        try {
          const res = await authFetch('/api/apps/remote-grant', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ module_id: remote.moduleId, app: remote.app, workspace_id: workspaceId }),
          });
          if (!res.ok) {
            throw new UserError(msg('apps.embed.remoteGrantHttp', { status: res.status }));
          }
          const data = (await res.json()) as { path?: string; expires_in?: number };
          const path = String(data.path || '').trim();
          if (!path) {
            throw new Error('remote-grant response missing path');
          }
          if (!cancelled) {
            setEmbedUrl(remoteAppGrantUrl(getApiUrl(), path, remote.rest));
            const delay = remoteGrantRenewDelayMs(data.expires_in);
            if (delay !== null) {
              renew = setTimeout(() => setReloadKey((k) => k + 1), delay);
            }
          }
        } catch (err) {
          if (!cancelled) {
            setEmbedError(errorText(err, msg('apps.embed.openFailed')));
          }
        }
      })();
      return () => {
        cancelled = true;
        if (renew) clearTimeout(renew);
      };
    }

    (async () => {
      try {
        const res = await authFetch('/api/apps/access-token', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            workspace_id: workspaceId,
            expires_minutes: 60,
            // The API locks the link to the app's own folder.
            app_id: record.id,
          }),
        });
        if (!res.ok) {
          throw new UserError(msg('apps.embed.accessTokenHttp', { status: res.status }));
        }
        const data = (await res.json()) as { access_token?: string };
        const token = String(data.access_token || '').trim();
        if (!token) {
          throw new Error('access-token response missing token');
        }
        if (!cancelled) {
          setEmbedUrl(withAppHtmlAccessToken(baseEmbedUrl, token));
        }
      } catch (err) {
        if (!cancelled) {
          setEmbedError(errorText(err, msg('apps.embed.tokenFailed')));
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [url, catalogUrl, baseEmbedUrl, reloadKey, workspaceId, record.id]);

  const handleLoad = useCallback(() => {
    // Same-origin bundled apps are proxied via /app-html/ — never flag them blocked.
    if (isBundledAppHtmlUrl(catalogUrl)) {
      setBlocked(false);
      return;
    }
    try {
      const doc = iframeRef.current?.contentDocument;
      if (doc && (!doc.body || doc.body.innerHTML === '')) {
        setBlocked(true);
        return;
      }
    } catch {
      // SecurityError = cross-origin page loaded successfully.
    }
    setBlocked(false);
  }, [catalogUrl]);

  const handleReload = () => {
    setBlocked(false);
    setReloadKey((k) => k + 1);
  };

  // Metadata is opt-in: the panel only shows it when the user asks for it here.
  const detailShown = activePanelSection === 'apps' && appDetailOpen;
  const toggleDetail = () => {
    if (detailShown) {
      setAppDetailOpen(false);
      return;
    }
    setAppDetailOpen(true);
    setActivePanelSection('apps');
  };

  const externalHref = embedUrl || withRemoteAppWorkspace(resolveAppExternalUrl(catalogUrl), workspaceId);

  useDocumentTitleDetail(record.name);

  const headerBtn = (active: boolean) =>
    cn(
      'flex h-8 w-8 items-center justify-center rounded-md transition-all',
      'hover:bg-muted hover:text-foreground',
      active ? 'bg-muted text-foreground' : 'text-muted-foreground',
    );

  // Edit names its target instead of assuming the open app: the list is every
  // app in the workspace, current one ticked, plus the app projects that open
  // straight in the editor. Apps that cannot be edited stay visible but greyed,
  // so the menu reads as the whole catalogue rather than a filtered remnant.
  const editItems: MenuEntry[] = [
    { id: 'apps-heading', kind: 'heading', label: tc('apps') },
    ...records.map((candidate) => ({
      id: `app-${candidate.id}`,
      label: candidate.name,
      checked: candidate.id === record.id,
      disabled: candidate.source !== 'module' || !onEdit,
      title:
        candidate.source === 'module'
          ? t('editMenu.editCopy', { name: candidate.name })
          : t('editMenu.external', { name: candidate.name }),
      onSelect: () => onEdit?.(candidate),
    })),
    ...(projects.length
      ? ([
          { id: 'sep-projects', kind: 'separator' },
          { id: 'projects-heading', kind: 'heading', label: t('editMenu.projects') },
          ...projects.map((project) => ({
            id: `project-${project.slug}`,
            label: `${project.icon_emoji ? `${project.icon_emoji} ` : ''}${project.title}`,
            title: t('editMenu.openProject', { name: project.title }),
            onSelect: () => onOpenProject(project),
          })),
        ] satisfies MenuEntry[])
      : []),
  ];

  return (
    <div className="flex h-full flex-col">
      <Header
        title={record.name}
        nav={
          <AppsMenuBar
            onNewApp={onNewApp}
            fileExtras={[{ id: 'all-apps', label: tShell('allApps'), onSelect: onBack }]}
            editItems={editItems}
            editDisabled={!APP_EDIT_ENABLED}
            editDisabledTitle={t('editUnavailable')}
            trailing={
              <span className="ms-2 min-w-0 truncate border-s border-border ps-2 text-xs font-medium text-foreground">
                {record.name}
              </span>
            }
          />
        }
        actions={
          <>
            <button
              type="button"
              onClick={toggleDetail}
              title={detailShown ? t('hideDetails') : t('showDetails')}
              className={headerBtn(detailShown)}
            >
              <Info size={16} />
            </button>
            <button
              type="button"
              onClick={handleReload}
              title={tc('reload')}
              className={headerBtn(false)}
            >
              <RefreshCw size={16} />
            </button>
            <a
              href={externalHref}
              target="_blank"
              rel="noopener noreferrer"
              title={tc('openInNewTab')}
              className={headerBtn(false)}
            >
              <ExternalLink size={16} />
            </a>
          </>
        }
      />

      {/* Body: full-width iframe. Detail lives in the left section panel. */}
      <div className="relative flex-1 overflow-hidden bg-muted/20">
        {embedError ? (
          <div className="flex h-full flex-col items-center justify-center gap-4 p-8 text-center">
            <AlertTriangle size={36} className="text-amber-500" />
            <div>
              <p className="font-semibold text-foreground">{t('errorTitle')}</p>
              <p className="mt-1 max-w-xs text-sm text-muted-foreground">{text(embedError)}</p>
            </div>
            <button
              type="button"
              onClick={handleReload}
              className="flex items-center gap-2 bg-workspace-accent px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-workspace-accent/90"
            >
              <RefreshCw size={14} />
              {tc('retry')}
            </button>
          </div>
        ) : blocked ? (
          <div className="flex h-full flex-col items-center justify-center gap-4 p-8 text-center">
            <AlertTriangle size={36} className="text-amber-500" />
            <div>
              <p className="font-semibold text-foreground">{t('blockedTitle')}</p>
              <p className="mt-1 max-w-xs text-sm text-muted-foreground">
                {t.rich('blocked', {
                  header: 'X-Frame-Options',
                  code: (chunks) => <code className="rounded bg-muted px-1 py-0.5 text-xs">{chunks}</code>,
                })}
              </p>
            </div>
            <a
              href={externalHref}
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-2 bg-workspace-accent px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-workspace-accent/90"
            >
              <ExternalLink size={14} />
              {t('open', { name: record.name })}
            </a>
          </div>
        ) : !embedUrl ? (
          <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
            {t('preparing')}
          </div>
        ) : (
          <iframe
            key={`${reloadKey}:${embedUrl}`}
            ref={iframeRef}
            src={embedUrl}
            title={record.name}
            onLoad={handleLoad}
            className="h-full w-full border-0"
            sandbox={appIframeSandbox(url)}
            allow="fullscreen"
          />
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Empty state
// ---------------------------------------------------------------------------

function EmptyState({ filtered }: { filtered: boolean }) {
  const t = useTranslations('apps.empty');
  if (filtered) {
    return (
      <p className="py-16 text-center text-sm text-muted-foreground">
        {t('noMatch')}
      </p>
    );
  }
  return (
    <div className="flex flex-col items-center justify-center gap-4 py-20 text-center">
      <AppWindow size={40} className="text-muted-foreground/30" />
      <div>
        <p className="font-medium text-foreground">{t('noAppsTitle')}</p>
        <p className="mt-1 max-w-sm text-sm text-muted-foreground">{t('noApps')}</p>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// App projects (built or copied in Nexus)
// ---------------------------------------------------------------------------

function AppProjectsStrip({ projects, onOpen }: { projects: AppProject[]; onOpen: (p: AppProject) => void }) {
  const t = useTranslations('apps.projects');
  if (!projects.length) return null;
  return (
    <section className="mb-6">
      <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {t('title')}
      </h2>
      <div className="grid grid-cols-[repeat(auto-fill,minmax(14rem,1fr))] gap-2">
        {projects.map((project) => (
          <button
            key={project.slug}
            type="button"
            onClick={() => onOpen(project)}
            className="flex items-start gap-2 border border-border bg-background p-3 text-start transition-colors hover:border-workspace-accent/50 hover:bg-muted/40"
          >
            <span className="text-lg leading-none">{project.icon_emoji || '✨'}</span>
            <span className="min-w-0 flex-1">
              <span dir="auto" className="block truncate text-sm font-medium text-foreground own-direction">{project.title}</span>
              <span className="block truncate text-xs text-muted-foreground">
                {project.submission
                  ? t('submitted', { branch: project.submission.branch })
                  : project.origin
                    ? t('copyOf', { app: project.origin.app_id })
                    : t('builtInNexus')}
              </span>
            </span>
            {project.dirty && (
              <span className="mt-1 h-2 w-2 shrink-0 rounded-full bg-amber-500" title={t('unsaved')} />
            )}
          </button>
        ))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function AppsPage() {
  const tenant = useTenant();
  const params = useParams();
  const urlWorkspaceId = params.workspaceId as string;
  const { setOpenAppModule, setAppDetailOpen } = useWorkspaceStore();
  const searchParams = useSearchParams();
  const router = useRouter();

  // The workspace's apps, shared with the panel, Home and quick open: the list held shows at once.
  const listedFor = useAppsStore((s) => s.workspaceId);
  const listed = useAppsStore((s) => s.apps);
  const listLoading = useAppsStore((s) => s.loading);
  const listError = useAppsStore((s) => s.error);
  const fetchApps = useAppsStore((s) => s.fetchApps);
  const current = listedFor === urlWorkspaceId;
  const apps = useMemo<AppRecord[]>(
    () => (current ? listed.filter((a) => a.installed && a.url).map((a) => toRecord(a as AppInfo)) : []),
    [current, listed],
  );
  const loading = !current || listLoading;
  const error = current && apps.length === 0 ? listError : null;
  const [activeApp, setActiveApp] = useState<AppRecord | null>(null);
  const [search, setSearch] = useState('');
  const [projects, setProjects] = useState<AppProject[]>([]);
  const [projectError, setProjectError] = useState<Text | null>(null);
  const { prompt, dialog: promptDialog } = usePrompt();
  const t = useTranslations('apps');
  const tc = useTranslations('common');
  const nav = useNavText();
  const text = useText();
  const schema = useAppsSchema();

  const views = useAppViews(urlWorkspaceId);
  // Category and module picked in the Apps sidebar (#1661), kept in the URL.
  const facets = useMemo(() => parseAppsFacets(searchParams), [searchParams]);

  // App projects need git storage; without it the section stays hidden.
  useEffect(() => {
    if (!urlWorkspaceId) return;
    appProjectsApi.list(urlWorkspaceId).then(setProjects).catch(() => setProjects([]));
  }, [urlWorkspaceId]);

  const handleNewApp = async () => {
    const title = await prompt({
      title: t('newApp.title'),
      description: t('newApp.description'),
      placeholder: t('newApp.placeholder'),
      confirmLabel: tc('create'),
    });
    if (!title) return;
    try {
      const created = await appProjectsApi.create(urlWorkspaceId, title.trim());
      router.push(appEditorPath(urlWorkspaceId, created.slug));
    } catch (e) {
      setProjectError(appProjectsErrorText(e));
    }
  };

  const handleEditModuleApp = async (record: AppRecord) => {
    try {
      const copy = await appProjectsApi.importModuleApp(urlWorkspaceId, record.id);
      router.push(appEditorPath(urlWorkspaceId, copy.slug));
    } catch (e) {
      setProjectError(appProjectsErrorText(e));
    }
  };

  // The open app rides into the right chat pane: manifest ``agent`` overrides
  // the Apps office agent when the workspace lists that agent.
  usePublishFeatureResource(
    activeApp
      ? {
          feature: 'apps',
          kind: 'app',
          id: activeApp.id,
          label: activeApp.name,
          ...(activeApp.app?.agent ? { agent: activeApp.app.agent } : {}),
        }
      : null,
  );

  useEffect(() => {
    return () => {
      setOpenAppModule(null);
      setAppDetailOpen(false);
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (urlWorkspaceId) void fetchApps(urlWorkspaceId);
  }, [urlWorkspaceId, fetchApps]);

  // Module apps and tenant-level external apps are one database. "Source" is a
  // property you can filter or group by — not a separate section.
  const records = useMemo(
    () => [...apps, ...tenant.apps.map(toTenantRecord)],
    [apps, tenant.apps],
  );

  // Sync activeApp with ?open= so navigating back to the database (without the
  // query param) clears the embed view.
  useEffect(() => {
    const openParam = searchParams?.get('open');
    if (!openParam) {
      setActiveApp(null);
      setOpenAppModule(null);
      setAppDetailOpen(false);
      return;
    }
    const record =
      records.find((r) => r.id === openParam) ??
      records.find((r) => r.modulePath === openParam);
    if (!record) return;
    setActiveApp(record);
    setOpenAppModule(record.source === 'module' ? recordToOpenModule(record) : null);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, records]);

  const handleClose = () => {
    setActiveApp(null);
    setOpenAppModule(null);
    setAppDetailOpen(false);
    router.replace(withAppsFacets(appsPath(urlWorkspaceId), facets));
  };

  // Opening an app never forces the metadata panel open — that stays opt-in.
  const handleOpen = (record: AppRecord) => {
    setActiveApp(record);
    setOpenAppModule(record.source === 'module' ? recordToOpenModule(record) : null);
    router.replace(withAppsFacets(appsPath(urlWorkspaceId, record.id), facets));
  };

  const view = views.activeView;
  const groups = useMemo(
    () => visibleAppGroups(schema, records, facets, view, search),
    [schema, records, facets, view, search],
  );

  const visibleCount = useMemo(() => visibleAppCount(groups), [groups]);

  // Embed view: replaces the entire page body
  if (activeApp) {
    return (
      <div className="flex h-full flex-col">
        {projectError && (
          <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600">
            {text(projectError)}
          </div>
        )}
        <EmbedView
          record={activeApp}
          records={records}
          projects={projects}
          onBack={handleClose}
          onNewApp={() => void handleNewApp()}
          onEdit={(target) => void handleEditModuleApp(target)}
          onOpenProject={(project) => router.push(appEditorPath(urlWorkspaceId, project.slug))}
        />
      </div>
    );
  }

  const isEmpty = !loading && !error && visibleCount === 0;

  return (
    <div className="flex h-full flex-col">
      <Header
        title={nav.label('apps')}
        subtitle={t('page.subtitle')}
        nav={<AppsMenuBar onNewApp={() => void handleNewApp()} />}
      />
      {promptDialog}
      {projectError && (
        <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600">
          {text(projectError)}
        </div>
      )}

      <div className="flex-1 overflow-auto">
        <div className="space-y-4 px-6 pb-6 pt-4">
          <PageHeader
            title={nav.label('apps')}
            description={t('page.subtitle')}
            // What the database below holds, after the facets, the view's filters and the search;
            // none until the apps have loaded.
            badge={loading && records.length === 0 ? undefined : t('count', { count: visibleCount })}
          />
          <ViewBar
            api={views}
            records={records}
            search={search}
            onSearchChange={setSearch}
            count={visibleCount}
          />
          {loading && (
            <div className="flex items-center justify-center py-20 text-sm text-muted-foreground">
              <AppWindow size={18} className="me-2 animate-pulse" /> {t('page.loading')}
            </div>
          )}
          {error && (
            <div className="border border-destructive/30 bg-destructive/10 p-4 text-sm text-destructive">
              {t('page.loadFailed', { error })}
            </div>
          )}
          <AppProjectsStrip
            projects={projects}
            onOpen={(project) => router.push(appEditorPath(urlWorkspaceId, project.slug))}
          />
          {isEmpty && <EmptyState filtered={records.length > 0} />}
          {!loading && !error && visibleCount > 0 && (
            <DatabaseBody view={view} groups={groups} onOpen={handleOpen} />
          )}
        </div>
      </div>
    </div>
  );
}
