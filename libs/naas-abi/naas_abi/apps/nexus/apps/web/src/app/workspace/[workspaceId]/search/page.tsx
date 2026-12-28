'use client';

/**
 * Workspace search across scopes: SPARQL topics (People, Organizations…), the
 * Nexus features (Apps, Chats, Files, Ontology…) and the Web.
 *
 * Without a scope the page is "All": the query runs in every scope switched on
 * in the sidebar and each answers with a short group. A scope opens on its own
 * with `?scope=<id>`: a topic gets its results, detail and ontology views, a
 * feature its full list, Web the multi-source search. All view state is in the
 * URL. Scopes are listed in `lib/search-scopes.ts`, searched by
 * `lib/search-providers.ts`; topics are configured in Settings → Search.
 */
import { useText } from '@/i18n/message';
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { LayoutGrid, RefreshCw, Search as SearchIcon, Settings2, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useNavText } from '@/components/shell/nav-registry';
import { Header } from '@/components/shell/header';
import { WorkspaceMark, WorkspaceMarkFrame } from '@/components/shell/workspace-mark';
import { AllScopesView, FeatureScopeView } from '@/components/search/scope-views';
import { TopicIcon } from '@/components/search/topic-icon';
import { TopicScopeView } from '@/components/search/topic-scope-view';
import { useSearchScopes } from '@/components/search/use-search-scopes';
import { WebSearchPanel } from '@/components/search/web-search-panel';
import { SearchMenuBar } from '@/components/search/search-menu-bar';
import { cn } from '@/lib/utils';
import { readSearchRoute, resolveScope, searchHref, type SearchRoute } from '@/lib/search-topics';
import { topicsApi } from '@/lib/search-topics-api';
import { useSearchScopesStore } from '@/stores/search-scopes';
import { useWorkspaceStore } from '@/stores/workspace';

const TYPE_DEBOUNCE_MS = 300;

export default function SearchPage() {
  return (
    <Suspense fallback={null}>
      <Search />
    </Suspense>
  );
}

function Search() {
  const t = useTranslations('search.page');
  const text = useText();
  const tc = useTranslations('common');
  const nav = useNavText();
  const workspaceId = useParams().workspaceId as string;
  const router = useRouter();
  const searchParams = useSearchParams();
  const route = useMemo(() => readSearchRoute(searchParams), [searchParams]);
  const { scopes, isOn, topics, canEdit, error: topicsError } = useSearchScopes(workspaceId);

  const activeId = resolveScope(scopes, route.scope);
  const active = scopes.find(s => s.id === activeId) || null;
  const topic = active?.kind === 'topic' ? topics.find(t => t.id === active.id) || null : null;
  const onScopes = useMemo(() => scopes.filter(isOn), [scopes, isOn]);

  const go = useCallback((next: Partial<SearchRoute>, mode: 'push' | 'replace' = 'push') => {
    const href = searchHref(workspaceId, { ...route, scope: activeId, ...next });
    if (mode === 'replace') router.replace(href, { scroll: false });
    else router.push(href, { scroll: false });
  }, [workspaceId, route, activeId, router]);

  // The box types freely; the URL (and so the query) follows after a pause.
  const [input, setInput] = useState(route.q);
  const typing = useRef(false);
  useEffect(() => { if (!typing.current) setInput(route.q); }, [route.q]);
  useEffect(() => {
    if (!typing.current) return;
    const id = setTimeout(() => { typing.current = false; go({ q: input.trim() }, 'replace'); }, TYPE_DEBOUNCE_MS);
    return () => clearTimeout(id);
  }, [input, go]);

  const placeholder = active
    ? t('placeholderScope', { scope: text(active.label).toLowerCase() })
    : t('placeholderAll', { count: onScopes.length });
  // Nothing asked yet: the landing, search box in the middle. The same form
  // moves to the top once there is a query, so typing never loses focus.
  const landing = !active && !route.q;
  // Highlights follow the box: emptied (typed away or cleared), the results show
  // without them at once, before the URL catches up with the box.
  const highlight = input.trim() ? route.q : '';

  // Search responses are cached for a day on the server; refresh reads the graphs again.
  const refreshAll = useSearchScopesStore(s => s.refreshAll);
  const [refreshing, setRefreshing] = useState(false);
  const refresh = useCallback(async () => {
    setRefreshing(true);
    try {
      await topicsApi.refreshCache(workspaceId);
    } catch {
      // The cache is best-effort: searching again still shows what the graphs hold.
    } finally {
      refreshAll();
      setRefreshing(false);
    }
  }, [workspaceId, refreshAll]);

  return (
    <div className="flex h-full flex-col">
      <Header
        title={nav.label('search')}
        subtitle={(active && text(active.description)) || t('subtitle')}
        nav={<SearchMenuBar workspaceId={workspaceId} canEdit={canEdit} />}
        actions={
          <button
            type="button"
            onClick={() => void refresh()}
            disabled={refreshing}
            title={t('refreshHint')}
            aria-label={t('refresh')}
            className="flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground transition-all hover:bg-muted hover:text-foreground disabled:opacity-60"
          >
            <RefreshCw size={16} className={cn(refreshing && 'animate-spin')} />
          </button>
        }
      />

      <div className="flex-1 overflow-auto p-4 sm:p-6">
        <div className={cn(landing
          ? 'mx-auto flex min-h-full max-w-2xl flex-col items-center justify-center gap-6 pb-[10vh] text-center'
          : 'mx-auto max-w-6xl space-y-4')}
        >
          {landing && <LandingHero />}

          <form
            role="search"
            onSubmit={(e) => {
              e.preventDefault();
              typing.current = false;
              // Enter always lands on the results, whichever tab is open; leaving
              // a tab is a step Back can undo, a new query on the results is not.
              go({ q: input.trim(), tab: 'results' }, route.tab === 'results' ? 'replace' : 'push');
            }}
            className={cn(
              'workspace-omni-search group flex items-center gap-3 rounded-xl border border-border bg-card shadow-sm',
              landing ? 'w-full px-4 py-3.5' : 'p-3',
            )}
          >
            <SearchIcon size={landing ? 20 : 18} className="text-muted-foreground" />
            <input
              type="search"
              value={input}
              // What one types follows its own text (D5); empty, the placeholder follows the page.
              dir={input ? 'auto' : undefined}
              autoFocus
              onChange={(e) => { typing.current = true; setInput(e.target.value); }}
              placeholder={placeholder}
              aria-label={placeholder}
              // The browser's own clear button is hidden: the ✕ below also clears the query in the URL.
              className={cn('min-w-0 flex-1 bg-transparent caret-[color:var(--workspace-accent,#22c55e)] outline-none focus-visible:ring-0 placeholder:text-muted-foreground [&::-webkit-search-cancel-button]:appearance-none', landing ? 'text-base' : 'text-sm')}
            />
            {input && (
              <button type="button" aria-label={tc('clearSearch')} onClick={() => { typing.current = false; setInput(''); go({ q: '' }, 'replace'); }}
                className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground">
                <X size={16} />
              </button>
            )}
          </form>

          {landing ? (
            /* The scopes switched on in the sidebar, i.e. what a search here will cover; one click opens it. */
            <nav aria-label={t('scopes')} className="flex flex-wrap items-center justify-center gap-2">
              {onScopes.map(scope => (
                <Link
                  key={scope.id}
                  href={searchHref(workspaceId, { scope: scope.id })}
                  title={text(scope.description)}
                  className="inline-flex items-center gap-1.5 border bg-secondary px-3 py-1 text-sm text-foreground transition-colors hover:border-workspace-accent hover:bg-workspace-accent-10 hover:text-workspace-accent"
                >
                  <TopicIcon name={scope.icon} /> {text(scope.label)}
                </Link>
              ))}
            </nav>
          ) : (
            /* Same scopes as the sidebar, for narrow screens where it is hidden. */
            <nav aria-label={t('scopes')} className="-mx-1 flex items-center gap-1.5 overflow-x-auto px-1 pb-1">
              <ScopeChip active={!active} href={searchHref(workspaceId, { q: route.q })}><LayoutGrid size={14} /> {tc('all')}</ScopeChip>
              {onScopes.map(scope => (
                <ScopeChip key={scope.id} active={scope.id === activeId} href={searchHref(workspaceId, { scope: scope.id, q: route.q })}>
                  <TopicIcon name={scope.icon} /> {text(scope.label)}
                </ScopeChip>
              ))}
              {active && !isOn(active) && (
                <ScopeChip active href={searchHref(workspaceId, { scope: active.id, q: route.q })}><TopicIcon name={active.icon} /> {text(active.label)}</ScopeChip>
              )}
              {canEdit && (
                <Link href={`/workspace/${encodeURIComponent(workspaceId)}/settings/search${topic ? `?topic=${encodeURIComponent(topic.id)}` : ''}`}
                  className="ms-auto inline-flex flex-shrink-0 items-center gap-1 px-2 py-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground">
                  <Settings2 size={14} /> {t('topics')}
                </Link>
              )}
            </nav>
          )}

          {topicsError && <div role="alert" className="rounded-lg border border-red-500/20 bg-red-500/10 p-3 text-sm text-red-500">{text(topicsError)}</div>}

          {landing ? null : !active ? (
            <AllScopesView workspaceId={workspaceId} scopes={onScopes} q={route.q} onScopes={onScopes.length} highlight={highlight} />
          ) : topic ? (
            <TopicScopeView
              workspaceId={workspaceId}
              topic={topic}
              route={route}
              canEdit={canEdit}
              highlight={highlight}
              onTab={(tab) => go({ tab })}
            />
          ) : active.kind === 'web' ? (
            <WebSearchPanel query={route.q} />
          ) : (
            <FeatureScopeView workspaceId={workspaceId} scope={active} q={route.q} highlight={highlight} />
          )}
        </div>
      </div>
    </div>
  );
}

/** The workspace's own mark and name, as on the workspace switcher. */
function LandingHero() {
  const t = useTranslations('search.page');
  const nav = useNavText();
  const workspace = useWorkspaceStore(state => state.getCurrentWorkspace());
  return (
    <div className="flex flex-col items-center gap-3">
      <WorkspaceMarkFrame
        className="h-20 w-20 rounded-2xl shadow-sm"
        backgroundColor={workspace?.theme?.logoUrl ? undefined : (workspace?.theme?.primaryColor || '#22c55e')}
      >
        <WorkspaceMark
          name={workspace?.name}
          icon={workspace?.icon}
          logoUrl={workspace?.theme?.logoUrl}
          logoEmoji={workspace?.theme?.logoEmoji}
          letterClassName="text-3xl font-bold text-white"
        />
      </WorkspaceMarkFrame>
      <h1 className="text-3xl font-semibold tracking-tight">{workspace?.name || nav.label('search')}</h1>
      <p className="text-sm text-muted-foreground">{t('landing')}</p>
    </div>
  );
}

function ScopeChip({ active, href, children }: { active: boolean; href: string; children: React.ReactNode }) {
  return (
    <Link
      href={href}
      scroll={false}
      aria-current={active ? 'page' : undefined}
      className={cn(
        'inline-flex flex-shrink-0 items-center gap-1.5 px-3 py-1.5 text-sm font-medium transition-colors',
        active ? 'bg-workspace-accent text-white' : 'bg-secondary hover:bg-secondary/80',
      )}
    >
      {children}
    </Link>
  );
}
