'use client';

/**
 * The open event, beside the table (as Orchestrations' run panel): what it is and when,
 * then Fields · Payload · Graph · Trace. Graph is the BFO 7-bucket graph of the events held,
 * centred on this one; Trace shows only when the event names its trace. Fields opens on what
 * authorized it (#1869): IAM's record of its call, its policy and the Simulator.
 */
import { useMemo, useState } from 'react';
import { Activity, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Tabs } from '@/components/ui/tabs';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import { Hint } from '@/app/settings/system/data/data-ui';
import { CopyButton } from '@/components/ui/copy-button';
import { JsonTree } from '@/app/settings/system/data/viewers/json-tree';
import { eventIdentity, type PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { buildEventGraphModel, emptyFilters, type GraphFilters } from '@/app/settings/system/events/event-graph-model';
import type { TracesApi } from '@/app/settings/system/traces/traces-api';
import { TraceView } from '@/app/settings/system/traces/trace-view';
import { cn } from '@/lib/utils';
import {
  actionFacts,
  eventActor,
  eventFields,
  eventTime,
  eventTraceId,
  isDenialType,
  isErrorType,
  typeLabel,
  typeService,
} from './activity-model';
import type { ActivityApi } from './activity-api';
import { AuthorizedBy } from './authorized-by';
import { EventGraphCanvas, useGraphParams } from './graph-canvas';

export type InspectorTab = 'fields' | 'payload' | 'graph' | 'trace';

/** The inspector's tabs (`activity.inspector.tabs` names them): Trace only when the event names one. */
export function inspectorTabs(event: PlatformEvent): InspectorTab[] {
  const tabs: InspectorTab[] = ['fields', 'payload', 'graph'];
  if (eventTraceId(event)) tabs.push('trace');
  return tabs;
}

function EventGraph({
  event,
  events,
  onPick,
}: {
  event: PlatformEvent;
  events: PlatformEvent[];
  onPick: (uri: string) => void;
}) {
  const { params, onParamChange, onSwitchView, onResetParams } = useGraphParams();
  const [filters, setFilters] = useState<GraphFilters>(emptyFilters);
  const [search, setSearch] = useState('');

  const held = useMemo(() => (events.some((e) => e._uri === event._uri) ? events : [event, ...events]), [event, events]);
  const model = useMemo(
    () => buildEventGraphModel(held, filters, { focusUri: event._uri, processCount: params.processCount }),
    [held, filters, event._uri, params.processCount],
  );

  return (
    <div className="activity-graph">
      <EventGraphCanvas
        model={model}
        params={params}
        filters={filters}
        searchValue={search}
        onParamChange={onParamChange}
        onSwitchView={onSwitchView}
        onResetParams={onResetParams}
        onFiltersChange={setFilters}
        onSearchChange={setSearch}
        onPickProcess={onPick}
      />
    </div>
  );
}

export function EventInspector({
  event,
  events,
  api,
  timeZone,
  tracesApi,
  onClose,
  onOpenEvent,
  onOpenTrace,
}: {
  event: PlatformEvent;
  /** The events held by the page: the graph draws them around this one. */
  events: PlatformEvent[];
  /** Reads what authorized the event; without it, Fields says nothing of it. */
  api?: Pick<ActivityApi, 'authorization'>;
  timeZone?: string;
  tracesApi: TracesApi;
  onClose: () => void;
  /** Another event picked in the graph, by IRI. */
  onOpenEvent: (uri: string) => void;
  onOpenTrace: (traceId: string) => void;
}) {
  const t = useTranslations('activity.inspector');
  const tc = useTranslations('common');
  const tabIds = inspectorTabs(event);
  const tabs = tabIds.map((id) => ({ id, label: t(`tabs.${id}`) }));
  const [picked, setPicked] = useState<InspectorTab>('fields');
  const tab = tabIds.includes(picked) ? picked : 'fields';
  const traceId = eventTraceId(event);
  const actor = eventActor(event);
  const actorName = eventIdentity(event)?.actor?.name ?? null;
  const fields = eventFields(event);
  const action = actionFacts(event);

  return (
    <aside
      className={cn('data-inspector activity-inspector', (tab === 'graph' || tab === 'trace') && 'activity-inspector-wide')}
      aria-label={t('label')}
    >
      <header className="data-inspector-header">
        <div className="data-inspector-top">
          <span className="data-inspector-icon">
            <Activity size={17} aria-hidden="true" />
          </span>
          <div className="data-inspector-heading">
            <h3 className={cn('data-inspector-title', (isErrorType(event._class_uri) || isDenialType(event._class_uri)) && 'text-destructive')}>
              {typeLabel(event._class_uri)}
            </h3>
            <div className="data-inspector-id">
              <code className="data-mono" title={event._uri}>
                {event._uri}
              </code>
              <CopyButton value={event._uri} label={t('copyIri')} />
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
            <span className="data-fact-label">{t('service')}</span>
            <span className="data-fact-value">{typeService(event._class_uri)}</span>
          </span>
          <span className="data-fact">
            <span className="data-fact-label">{tc('when')}</span>
            <span className="data-fact-value">{absoluteTime(eventTime(event), timeZone) || '—'}</span>
          </span>
          {actor ? (
            <span className="data-fact">
              <span className="data-fact-label">{tc('actor')}</span>
              <span className="data-fact-value" title={actor}>
                {actorName ?? actor}
              </span>
            </span>
          ) : null}
          {action ? (
            <>
              <span className="data-fact">
                <span className="data-fact-label">{t('action')}</span>
                <span className="data-fact-value data-mono">{action.action}</span>
              </span>
              {action.outcome ? (
                <span className="data-fact">
                  <span className="data-fact-label">{t('outcome')}</span>
                  <span className="data-fact-value" title={action.reason ?? undefined}>
                    {action.reason ? `${action.outcome} (${action.reason})` : action.outcome}
                  </span>
                </span>
              ) : null}
              <span className="data-fact">
                <span className="data-fact-label">{tc('policy')}</span>
                <span className="data-fact-value data-mono" title={action.policy ?? undefined}>
                  {action.policy ? `${action.policy}${action.statement ? ` ${action.statement}` : ''}` : t('noneMatched')}
                </span>
              </span>
            </>
          ) : null}
          {event._seq !== null && event._seq !== undefined ? (
            <span className="data-fact">
              <span className="data-fact-label">{t('seq')}</span>
              <span className="data-fact-value">{event._seq}</span>
            </span>
          ) : null}
        </div>
        <Tabs label={t('views')} className="mt-3" value={tab} onChange={setPicked} items={tabs} />
      </header>
      <div className="data-inspector-body">
        {tab === 'fields' ? (
          <>
            {api ? <AuthorizedBy event={event} api={api} onOpenEvent={onOpenEvent} /> : null}
            {fields.length ? (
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
            )}
          </>
        ) : tab === 'payload' ? (
          <JsonTree value={event} />
        ) : tab === 'graph' ? (
          <EventGraph event={event} events={events} onPick={onOpenEvent} />
        ) : traceId ? (
          <TraceView
            api={tracesApi}
            traceId={traceId}
            compact
            onExpand={() => onOpenTrace(traceId)}
            onOpenTrace={onOpenTrace}
          />
        ) : null}
      </div>
    </aside>
  );
}
