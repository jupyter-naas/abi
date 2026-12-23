'use client';

/**
 * The open request, beside the table (as Activity's event inspector): what was asked, by whom,
 * when and how it was answered, then Request · Trace. Trace shows once the request names its
 * trace (#1864); the events of the same trace come with it (#1873, after #1864).
 */
import { useState } from 'react';
import { ArrowLeftRight, X } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { Ltr } from '@/components/ui/ltr';
import { Button } from '@/components/ui/button';
import { Tabs } from '@/components/ui/tabs';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import { Hint } from '@/app/settings/system/data/data-ui';
import { CopyButton } from '@/components/ui/copy-button';
import { MethodPill, StatusCode } from '@/app/settings/system/data/services/activity-log';
import type { TracesApi } from '@/app/settings/system/traces/traces-api';
import { TraceView } from '@/app/settings/system/traces/trace-view';
import { cn } from '@/lib/utils';
import { actorLabel, formatDuration, requestFields, requestTabs, type RequestTab } from './requests-model';
import type { RequestRow } from './requests-types';

export function RequestInspector({
  row,
  timeZone,
  tracesApi,
  onClose,
  onOpenActor,
  onOpenTrace,
}: {
  row: RequestRow;
  timeZone?: string;
  tracesApi: TracesApi;
  onClose: () => void;
  onOpenActor: (actor: string) => void;
  onOpenTrace: (traceId: string) => void;
}) {
  const t = useTranslations('requests.inspector');
  const tc = useTranslations('common');
  const format = useFormatter();
  const tabs = requestTabs(row).map((item) => ({ id: item.id, label: t(`tabs.${item.id}`) }));
  const [picked, setPicked] = useState<RequestTab>('request');
  const tab = tabs.some((item) => item.id === picked) ? picked : 'request';
  const fields = requestFields(row);

  return (
    <aside className={cn('data-inspector activity-inspector', tab === 'trace' && 'activity-inspector-wide')} aria-label={t('label')}>
      <header className="data-inspector-header">
        <div className="data-inspector-top">
          <span className="data-inspector-icon">
            <ArrowLeftRight size={17} aria-hidden="true" />
          </span>
          <div className="data-inspector-heading">
            <h3 className="data-inspector-title">
              <MethodPill method={row.method ?? undefined} /> <Ltr className="font-mono text-sm">{row.path ?? '—'}</Ltr>
            </h3>
            <div className="data-inspector-id">
              <code className="data-mono" title={row.id}>
                {row.correlation_id ?? row.id}
              </code>
              <CopyButton value={row.correlation_id ?? row.id} label={t('copyId')} />
            </div>
          </div>
          <Hint label={tc('close')} shortcut="Esc">
            <Button variant="ghost" size="icon" aria-label={tc('close')} onClick={onClose}>
              <X size={16} aria-hidden="true" />
            </Button>
          </Hint>
        </div>
        <div className="data-inspector-facts">
          <span className="data-fact">
            <span className="data-fact-label">{tc('status')}</span>
            <span className="data-fact-value">
              <StatusCode status={row.status ?? undefined} />
            </span>
          </span>
          <span className="data-fact">
            <span className="data-fact-label">{tc('duration')}</span>
            <span className="data-fact-value">{formatDuration(format, row.duration_ms)}</span>
          </span>
          <span className="data-fact">
            <span className="data-fact-label">{tc('when')}</span>
            <span className="data-fact-value">{absoluteTime(row.at, timeZone) || '—'}</span>
          </span>
          <span className="data-fact">
            <span className="data-fact-label">{tc('actor')}</span>
            <button type="button" className="data-fact-value activity-list-name" title={row.actor} onClick={() => onOpenActor(row.actor)}>
              {actorLabel(row)}
            </button>
          </span>
        </div>
        <Tabs label={t('views')} className="mt-3" value={tab} onChange={setPicked} items={tabs} />
      </header>
      <div className="data-inspector-body">
        {tab === 'request' ? (
          fields.length ? (
            <dl className="activity-fields" data-fields="">
              {fields.map((field) => (
                <div key={field.key} className="contents">
                  <dt>{field.key}</dt>
                  <dd dir="auto" className="own-direction">{field.value}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="text-sm text-muted-foreground">{t('noFields')}</p>
          )
        ) : row.trace_id ? (
          <TraceView
            api={tracesApi}
            traceId={row.trace_id}
            compact
            onExpand={() => onOpenTrace(row.trace_id as string)}
            onOpenTrace={onOpenTrace}
          />
        ) : null}
      </div>
    </aside>
  );
}
