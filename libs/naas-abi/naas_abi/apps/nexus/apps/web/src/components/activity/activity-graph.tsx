'use client';

/**
 * The Graph tab: the events the Events tab lists (its filters and search, from the URL, applied
 * by the server), drawn as BFO processes in the 7 buckets, with the graph's own toolbar and
 * parameters (`event-graph-canvas`). The filters are shown by name and taken off here; they are
 * edited in Events, which keeps them. A process clicked opens the inspector (`event=` in the
 * URL), whose Payload is the event's JSON. Live, the events stored from then on join the
 * graph; Paused, they wait.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Share2, SlidersHorizontal, X } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import type { Failure } from '@/app/settings/system/data/data-api';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { buildEventGraphModel, emptyFilters, type GraphFilters } from '@/app/settings/system/events/event-graph-model';
import { EVENTS_PAGE, type ActivityApi } from './activity-api';
import { FACET_KEYS, facetChoices, facetsKey, hasFacets, type EventFacets, type FacetKey } from './activity-facets';
import { mergeLive, newestSeq, type LiveStream } from './activity-live';
import { useLiveEvents, type LiveState } from './activity-live-ui';
import type { EventSummary, EventTypeRow } from './activity-types';
import { EventGraphCanvas, useGraphParams } from './graph-canvas';

const FACET_LABELS: Record<FacetKey, string> = { type: 'Type', service: 'Service', actor: 'Actor', workspace: 'Workspace' };

export interface FilterChip {
  key: FacetKey;
  value: string;
  negated: boolean;
  label: string;
}

/** The URL's filters, one chip each, by name when the types or the frame's summary know it. */
export function filterChips(facets: EventFacets, types: EventTypeRow[], summary: EventSummary | null): FilterChip[] {
  const choices = facetChoices(types, summary);
  const name = (key: FacetKey, value: string) => choices[key].find((c) => c.value === value)?.label ?? value;
  const chips: FilterChip[] = [];
  for (const key of FACET_KEYS) {
    for (const value of facets[key].any) {
      chips.push({ key, value, negated: false, label: `${FACET_LABELS[key]} is ${name(key, value)}` });
    }
    for (const value of facets[key].none) {
      chips.push({ key, value, negated: true, label: `${FACET_LABELS[key]} is not ${name(key, value)}` });
    }
  }
  return chips;
}

/** `facets` without `chip`'s value. */
export function withoutChip(facets: EventFacets, chip: FilterChip): EventFacets {
  const values = facets[chip.key];
  return {
    ...facets,
    [chip.key]: chip.negated
      ? { any: values.any, none: values.none.filter((v) => v !== chip.value) }
      : { any: values.any.filter((v) => v !== chip.value), none: values.none },
  };
}

export function ActivityGraph({
  api,
  types,
  facets,
  q,
  frame,
  focusUri,
  nonce,
  onFacets,
  onSearch,
  onEditFilters,
  onOpen,
  onRows,
  live,
  paused,
  onLiveState,
}: {
  api: ActivityApi;
  types: EventTypeRow[];
  /** The URL's filters: what the server narrows the log to (the Events tab's). */
  facets: EventFacets;
  q: string;
  /** The page's frame: its summary names the actors and workspaces filtered on. */
  frame: { since: string; until: string };
  /** The open event: the graph centres on it. */
  focusUri: string | null;
  nonce: number;
  onFacets: (facets: EventFacets) => void;
  onSearch: (q: string) => void;
  /** To Events, to change the filters. */
  onEditFilters: () => void;
  /** A process clicked, by IRI. */
  onOpen: (uri: string) => void;
  /** The events drawn, for the inspector. */
  onRows: (rows: PlatformEvent[]) => void;
  live: LiveStream;
  paused: boolean;
  /** What the stream does, for the page's Live. */
  onLiveState: (state: LiveState) => void;
}) {
  const [rows, setRows] = useState<PlatformEvent[] | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [summary, setSummary] = useState<EventSummary | null>(null);
  const { params, onParamChange, onSwitchView, onResetParams } = useGraphParams();
  const [graphFilters, setGraphFilters] = useState<GraphFilters>(emptyFilters);
  const [graphSearch, setGraphSearch] = useState('');
  const urlKey = facetsKey(facets);

  useEffect(() => {
    let live = true;
    void api.summary({ since: frame.since, until: frame.until }).then((read) => {
      if (live) setSummary(read.ok ? read.data : null);
    });
    return () => {
      live = false;
    };
  }, [api, frame.since, frame.until, nonce]);

  useEffect(() => {
    let live = true;
    setRows(null);
    setFailure(null);
    void api.events({ facets, q, limit: EVENTS_PAGE }).then((read) => {
      if (!live) return;
      if (read.ok) {
        setRows(read.data);
      } else {
        setFailure(read);
        setRows([]);
      }
    });
    return () => {
      live = false;
    };
    // `facets` is read through its key: the same filters, the same read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, urlKey, q, nonce]);

  useEffect(() => {
    if (rows) onRows(rows);
  }, [rows, onRows]);

  const onLive = useCallback((events: PlatformEvent[]) => setRows((current) => (current ? mergeLive(current, events) : current)), []);
  const liveState = useLiveEvents({
    stream: live,
    enabled: !paused && rows !== null && failure === null,
    query: { facets, q },
    queryKey: `${urlKey}|${q}|${nonce}`,
    afterSeq: newestSeq(rows ?? []),
    onEvents: onLive,
  });
  // The page's one Live (its header) shows this stream's state.
  useEffect(() => onLiveState(liveState), [liveState, onLiveState]);

  const model = useMemo(
    () => buildEventGraphModel(rows ?? [], graphFilters, { focusUri, processCount: params.processCount }),
    [rows, graphFilters, focusUri, params.processCount],
  );
  const chips = useMemo(() => filterChips(facets, types, summary), [facets, types, summary]);
  const drawn = model.nodes.filter((node) => node.isProcess).length;
  const narrowed = hasFacets(facets) || Boolean(q);

  return (
    <section className="activity-graph-db" aria-label="Graph" data-activity-graph="">
      <div className="activity-graph-bar">
        <div className="activity-graph-filters" aria-label="Filters">
          {chips.map((chip) => (
            <Badge key={`${chip.key}-${chip.negated ? 'not' : 'is'}-${chip.value}`} variant="outline">
              {chip.label}
              <button
                type="button"
                className="activity-graph-chip-remove"
                aria-label={`Remove the filter ${chip.label}`}
                onClick={() => onFacets(withoutChip(facets, chip))}
              >
                <X size={12} aria-hidden="true" />
              </button>
            </Badge>
          ))}
          {q ? (
            <Badge variant="outline">
              Search: {q}
              <button type="button" className="activity-graph-chip-remove" aria-label="Clear the search" onClick={() => onSearch('')}>
                <X size={12} aria-hidden="true" />
              </button>
            </Badge>
          ) : null}
          {!narrowed ? <span className="text-xs text-muted-foreground">Every event</span> : null}
          <Button variant="ghost" size="sm" onClick={onEditFilters}>
            <SlidersHorizontal size={14} aria-hidden="true" /> Filter in Events
          </Button>
        </div>
        {rows ? (
          <span className="activity-graph-count">
            {drawn} of {model.matchedProcessCount} processes drawn, from the {rows.length.toLocaleString('en-US')} newest events
          </span>
        ) : null}
      </div>
      {failure ? <Notice tone="error">The event log cannot be read: {failure.reason}</Notice> : null}
      {rows === null ? (
        <Loading label="Reading the event log…" />
      ) : rows.length === 0 ? (
        failure ? null : (
          <EmptyState
            icon={<Share2 size={22} strokeWidth={1.5} />}
            title={narrowed ? 'No event matches' : 'No event recorded yet'}
            description={narrowed ? 'Change the filters or the search.' : 'Processes appear here as the platform records events.'}
          />
        )
      ) : (
        <div className="activity-graph-canvas">
          <EventGraphCanvas
            model={model}
            params={params}
            filters={graphFilters}
            searchValue={graphSearch}
            onParamChange={onParamChange}
            onSwitchView={onSwitchView}
            onResetParams={onResetParams}
            onFiltersChange={setGraphFilters}
            onSearchChange={setGraphSearch}
            onPickProcess={onOpen}
          />
        </div>
      )}
    </section>
  );
}
