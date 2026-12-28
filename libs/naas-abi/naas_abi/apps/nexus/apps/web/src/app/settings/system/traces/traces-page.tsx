'use client';

/**
 * The Traces page (Settings › System › Traces): how it ran. Two modes over the same spans,
 * in `?view=`: Search (the default) finds traces and reads one; Live follows the calls as
 * they happen, and its tap runs only while Live is open. A live row opens its trace in
 * Search. `TraceView` stays embeddable on its own (`compact`, `onExpand`), as a run's Trace
 * tab in Orchestrations does.
 */
import './traces.css';

import { useCallback, useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Radio, Search, Waypoints } from 'lucide-react';
import { PageHeader } from '@/components/ui/page-header';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import { SystemTraffic } from '../system-traffic';
import {
  TRACES_MODES,
  systemTracePath,
  tracesModeOf,
  type TracesMode,
} from '../system-tabs';
import { TracesTab } from './traces';
import type { TracesApi } from './traces-api';

const MODE_ICONS: Record<TracesMode, React.ReactNode> = {
  search: <Search size={14} aria-hidden="true" />,
  live: <Radio size={14} aria-hidden="true" />,
};


/** `?view=` for `mode`, the rest of the query kept; Live drops the open trace and span. */
export function tracesModeQuery(params: URLSearchParams, mode: TracesMode): string {
  const next = new URLSearchParams(params.toString());
  if (mode === 'live') {
    next.set('view', 'live');
    next.delete('trace');
    next.delete('span');
  } else {
    next.delete('view');
  }
  return next.toString();
}

export function TracesPage({ api, nonce = 0 }: { api?: TracesApi; nonce?: number }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const mode = tracesModeOf(params.get('view'));
  const t = useTranslations('settings.platform.system');
  const modes: TabItem<TracesMode>[] = useMemo(
    () => TRACES_MODES.map((m) => ({ id: m.id, label: t(`tracesModes.${m.id}`), icon: MODE_ICONS[m.id] })),
    [t],
  );

  const openMode = useCallback(
    (next: TracesMode) => {
      if (next === mode) return;
      const query = tracesModeQuery(new URLSearchParams(params.toString()), next);
      router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    },
    [mode, params, pathname, router],
  );

  // A live call's trace opens in Search; Back returns to Live.
  const openTrace = useCallback((traceId: string) => router.push(systemTracePath(traceId)), [router]);

  return (
    <div className="traces-page" data-traces-mode={mode}>
      <div className="traces-page-head">
        <PageHeader
          leading={
            <span className="traces-page-icon" aria-hidden="true">
              <Waypoints size={18} />
            </span>
          }
          title={t('views.traces.title')}
          description={t('views.traces.description')}
        />
        <Tabs items={modes} value={mode} onChange={openMode} label={t('tracesPage.modesLabel')} className="mt-3" />
      </div>
      <div className="traces-page-panel" role="tabpanel" aria-label={t(`tracesModes.${mode}`)}>
        {mode === 'live' ? (
          <div className="traces-page-live">
            <SystemTraffic onOpenTrace={openTrace} />
          </div>
        ) : (
          <TracesTab api={api} nonce={nonce} />
        )}
      </div>
    </div>
  );
}
