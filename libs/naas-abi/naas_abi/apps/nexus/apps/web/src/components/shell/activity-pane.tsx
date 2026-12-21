'use client';

/**
 * The Activity panel: the recent changes of the page's resource ("This page") or of the whole
 * workspace, among what the reader may read. Toggled from the topnav, beside the Abi pane.
 * Its rows are Platform Settings' Recent changes rows (`HistoryItem`).
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { usePathname, useSearchParams } from 'next/navigation';
import { History, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import { HistoryItem, RelativeTime } from '@/app/settings/system/data/data-ui';
import '@/app/settings/system/data/data.css';
import {
  activityHref,
  activityScopeForRoute,
  activitySummary,
  createActivityApi,
  resourceLabel,
  type ActivityApi,
  type ActivityEntry,
  type ActivityScope,
} from '@/lib/workspace-activity';
import { ACTIVITY_PANE_WIDTH } from '@/lib/shell-columns';
import { msg, useText, UserError, type Text } from '@/i18n/message';
import { authFetch } from '@/stores/auth';
import { useWorkspaceStore } from '@/stores/workspace';

export type ActivityFilter = 'page' | 'workspace';

const PAGE_SIZE = 30;
const defaultApi = createActivityApi((url, init) => authFetch(url, init));

/** Mounted by the workspace layout while the panel is open. */
export function ActivityPane() {
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const setOpen = useWorkspaceStore((s) => s.setActivityPanelOpen);
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const search = searchParams?.toString() ?? '';
  const pageScope = useMemo(
    () => activityScopeForRoute(pathname, new URLSearchParams(search), workspaceId),
    [pathname, search, workspaceId],
  );
  if (!workspaceId) return null;
  return <ActivityPanel workspaceId={workspaceId} pageScope={pageScope} api={defaultApi} onClose={() => setOpen(false)} />;
}

export function ActivityPanel({
  workspaceId,
  pageScope,
  api,
  onClose,
}: {
  workspaceId: string;
  /** What the page shows, or null where the workspace records nothing. */
  pageScope: ActivityScope | null;
  api: ActivityApi;
  onClose: () => void;
}) {
  const t = useTranslations('shell.activityPane');
  const tc = useTranslations('common');
  const text = useText();
  const [chosen, setChosen] = useState<ActivityFilter>('page');
  const filter: ActivityFilter = pageScope ? chosen : 'workspace';
  const scope = filter === 'page' ? pageScope : null;
  const scopeKey = `${workspaceId}|${scope?.resourceType ?? ''}|${scope?.resourceId ?? ''}`;

  const [entries, setEntries] = useState<ActivityEntry[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  // The API's reason as it says it, else ours.
  const [failure, setFailure] = useState<Text | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  // The scope on show: a page asked for under another scope is dropped.
  const shownKey = useRef(scopeKey);

  useEffect(() => {
    const controller = new AbortController();
    shownKey.current = scopeKey;
    setEntries(null);
    setNext(null);
    setFailure(null);
    api
      .page(workspaceId, scope, { limit: PAGE_SIZE, signal: controller.signal })
      .then((page) => {
        if (controller.signal.aborted) return;
        setEntries(page.entries);
        setNext(page.next_before);
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        setFailure(error instanceof UserError ? error.text : error instanceof Error ? error.message : msg('shell.activityPane.loadFailed'));
      });
    return () => controller.abort();
    // scopeKey stands for the scope: a new object each render must not refetch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, scopeKey]);

  const loadMore = () => {
    if (!next) return;
    const askedFor = scopeKey;
    setLoadingMore(true);
    api
      .page(workspaceId, scope, { limit: PAGE_SIZE, before: next })
      .then((page) => {
        if (shownKey.current !== askedFor) return;
        setEntries((shown) => [...(shown ?? []), ...page.entries]);
        setNext(page.next_before);
      })
      .catch((error: unknown) => setFailure(error instanceof UserError ? error.text : error instanceof Error ? error.message : msg('shell.activityPane.loadFailed')))
      .finally(() => setLoadingMore(false));
  };

  return (
    <aside
      className="flex h-full max-w-full shrink-0 flex-col border-l border-border/50 bg-background"
      style={{ width: ACTIVITY_PANE_WIDTH }}
      aria-label={tc('activity')}
      data-activity-pane="true"
    >
      <div className="flex h-10 shrink-0 items-center justify-between border-b border-border/50 pl-3 pr-1">
        <span className="flex items-center gap-1.5 text-sm font-semibold">
          <History size={14} aria-hidden="true" /> {tc('activity')}
        </span>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
          style={{ borderRadius: 'var(--org-border-radius, 0px)' }}
          title={t('close')}
          aria-label={t('close')}
        >
          <X size={16} />
        </button>
      </div>
      <div className="shrink-0 px-3 pt-2">
        <Tabs<ActivityFilter>
          label={t('scope')}
          variant="segmented"
          fill
          value={filter}
          onChange={setChosen}
          items={[
            { id: 'page', label: t('thisPage'), disabled: !pageScope },
            { id: 'workspace', label: tc('thisWorkspace') },
          ]}
        />
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
        {failure && (
          <Notice tone="error" className="mt-3">
            {text(failure)}
          </Notice>
        )}
        {!entries && !failure && <Loading className="mt-3" />}
        {entries && entries.length === 0 && (
          <EmptyState
            icon={<History size={22} strokeWidth={1.5} />}
            title={t('emptyTitle')}
            description={filter === 'page' ? t('emptyPage') : t('emptyWorkspace')}
          />
        )}
        {entries && entries.length > 0 && (
          <ol className="data-history" aria-label={t('recentChanges')}>
            {entries.map((entry) => (
              <ActivityRow key={entry.id} workspaceId={workspaceId} entry={entry} />
            ))}
          </ol>
        )}
        {entries && next && (
          <Button variant="ghost" size="sm" className="mt-2 w-full" onClick={loadMore} disabled={loadingMore}>
            {loadingMore ? tc('loading') : tc('loadMore')}
          </Button>
        )}
      </div>
    </aside>
  );
}

/**
 * One change: "<actor> <did> <resource>" as one run of text that wraps like a sentence, then
 * what it did, when it says more than the name, and when. A deleted resource is not a link.
 */
function ActivityRow({ workspaceId, entry }: { workspaceId: string; entry: ActivityEntry }) {
  const t = useTranslations('shell.activityPane');
  const actor = entry.actor || entry.actor_id || t('someone');
  const deleted = entry.action === 'deleted';
  const href = deleted ? null : activityHref(workspaceId, entry);
  const label = resourceLabel(entry);
  const summary = activitySummary(entry);
  return (
    <HistoryItem
      actor={actor}
      line={t.rich('row', {
        actor,
        action: entry.action,
        type: entry.resource_type,
        label,
        strong: (chunks) => <strong>{chunks}</strong>,
        resource: (chunks) =>
          href ? (
            <Link href={href} className="font-medium text-primary hover:underline" title={entry.resource_id}>
              {chunks}
            </Link>
          ) : (
            <span
              className={deleted ? 'text-muted-foreground line-through' : 'font-medium'}
              title={entry.resource_id}
              data-deleted={deleted ? 'true' : undefined}
            >
              {chunks}
            </span>
          ),
      })}
      meta={
        <>
          {summary ? <span className="truncate">{summary} ·</span> : null} <RelativeTime iso={entry.at} />
        </>
      }
    />
  );
}
