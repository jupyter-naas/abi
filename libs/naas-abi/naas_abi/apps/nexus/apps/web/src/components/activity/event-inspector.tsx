'use client';

/**
 * The open event, beside the table (as Orchestrations' run panel): what it is and when,
 * then Fields · Payload · Graph · Trace. Graph is the BFO 7-bucket graph of the events held,
 * centred on this one; Trace shows only when the event names its trace.
 */
import { useCallback, useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { Activity, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Loading } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import { CopyButton, Hint } from '@/app/settings/system/data/data-ui';
import { JsonTree } from '@/app/settings/system/data/viewers/json-tree';
import { eventIdentity, type PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { buildEventGraphModel, emptyFilters, type GraphFilters } from '@/app/settings/system/events/event-graph-model';
import {
  DEFAULT_VIEW,
  defaultGraphParams,
  readStoredParams,
  writeStoredParams,
  type GraphParams,
  type GraphView,
} from '@/app/settings/system/events/event-graph-params';
import type { TracesApi } from '@/app/settings/system/traces/traces-api';
import { TraceView } from '@/app/settings/system/traces/trace-view';
import { cn } from '@/lib/utils';
import { eventActor, eventFields, eventTime, eventTraceId, isErrorType, typeLabel, typeService } from './activity-model';

// The graph draws on a canvas with its own physics: loaded when its tab opens.
const EventGraphCanvas = dynamic(
  () => import('@/app/settings/system/events/event-graph-canvas').then((m) => m.EventGraphCanvas),
  { ssr: false, loading: () => <Loading label="Drawing the graph…" /> },
);

export type InspectorTab = 'fields' | 'payload' | 'graph' | 'trace';

export function inspectorTabs(event: PlatformEvent): { id: InspectorTab; label: string }[] {
  const tabs: { id: InspectorTab; label: string }[] = [
    { id: 'fields', label: 'Fields' },
    { id: 'payload', label: 'Payload' },
    { id: 'graph', label: 'Graph' },
  ];
  if (eventTraceId(event)) tabs.push({ id: 'trace', label: 'Trace' });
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
  const [params, setParams] = useState<GraphParams>(() =>
    typeof window === 'undefined' ? defaultGraphParams(DEFAULT_VIEW) : readStoredParams(),
  );
  const [filters, setFilters] = useState<GraphFilters>(emptyFilters);
  const [search, setSearch] = useState('');

  const update = useCallback((next: GraphParams) => {
    setParams(next);
    writeStoredParams(next);
  }, []);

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
        onParamChange={(key, value) => update({ ...params, [key]: value } as GraphParams)}
        onSwitchView={(view: GraphView) => update({ ...defaultGraphParams(view), processCount: params.processCount })}
        onResetParams={() => update(defaultGraphParams(params.view))}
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
  timeZone,
  tracesApi,
  onClose,
  onOpenEvent,
  onOpenTrace,
}: {
  event: PlatformEvent;
  /** The events held by the page: the graph draws them around this one. */
  events: PlatformEvent[];
  timeZone?: string;
  tracesApi: TracesApi;
  onClose: () => void;
  /** Another event picked in the graph, by IRI. */
  onOpenEvent: (uri: string) => void;
  onOpenTrace: (traceId: string) => void;
}) {
  const tabs = inspectorTabs(event);
  const [picked, setPicked] = useState<InspectorTab>('fields');
  const tab = tabs.some((t) => t.id === picked) ? picked : 'fields';
  const traceId = eventTraceId(event);
  const actor = eventActor(event);
  const actorName = eventIdentity(event)?.actor?.name ?? null;
  const fields = eventFields(event);

  return (
    <aside
      className={cn('data-inspector activity-inspector', (tab === 'graph' || tab === 'trace') && 'activity-inspector-wide')}
      aria-label="Selected event"
    >
      <header className="data-inspector-header">
        <div className="data-inspector-top">
          <span className="data-inspector-icon">
            <Activity size={17} aria-hidden="true" />
          </span>
          <div className="data-inspector-heading">
            <h3 className={cn('data-inspector-title', isErrorType(event._class_uri) && 'text-destructive')}>
              {typeLabel(event._class_uri)}
            </h3>
            <div className="data-inspector-id">
              <code className="data-mono" title={event._uri}>
                {event._uri}
              </code>
              <CopyButton value={event._uri} label="Copy event IRI" />
            </div>
          </div>
          <Hint label="Close" shortcut="Esc">
            <Button variant="ghost" size="icon" aria-label="Close" onClick={onClose}>
              <X size={16} aria-hidden="true" />
            </Button>
          </Hint>
        </div>
        <div className="data-inspector-facts">
          <span className="data-fact">
            <span className="data-fact-label">Service</span>
            <span className="data-fact-value">{typeService(event._class_uri)}</span>
          </span>
          <span className="data-fact">
            <span className="data-fact-label">When</span>
            <span className="data-fact-value">{absoluteTime(eventTime(event), timeZone) || '—'}</span>
          </span>
          {actor ? (
            <span className="data-fact">
              <span className="data-fact-label">Actor</span>
              <span className="data-fact-value" title={actor}>
                {actorName ?? actor}
              </span>
            </span>
          ) : null}
          {event._seq !== null && event._seq !== undefined ? (
            <span className="data-fact">
              <span className="data-fact-label">Seq</span>
              <span className="data-fact-value">{event._seq}</span>
            </span>
          ) : null}
        </div>
        <Tabs label="Event views" className="mt-3" value={tab} onChange={setPicked} items={tabs} />
      </header>
      <div className="data-inspector-body">
        {tab === 'fields' ? (
          fields.length ? (
            <dl className="activity-fields" data-fields="">
              {fields.map((field) => (
                <div key={field.key} className="contents">
                  <dt>{field.key}</dt>
                  <dd>{field.value}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="text-sm text-muted-foreground">This event carries no field of its own.</p>
          )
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
