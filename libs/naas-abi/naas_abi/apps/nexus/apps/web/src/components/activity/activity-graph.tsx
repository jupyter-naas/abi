'use client';

/**
 * The Events database's Graph view (#1920): the events the view holds (its filters and search,
 * applied by the server; live ones joining them) drawn as BFO processes in the 7 buckets
 * (`event-graph-canvas`). The bar's filter and search are the graph's (#1937): the canvas has no
 * search or filters of its own, only its parameters and its time range, above it; what it drew
 * is said below it, above Load older (#1942). Ctrl + scroll zooms it. A process
 * clicked opens the inspector beside it (`event=` in the URL), and the open event is the one the
 * graph centres on.
 */
import { useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { buildEventGraphModel, emptyFilters, type GraphFilters } from '@/app/settings/system/events/event-graph-model';
import { EventGraphCanvas, useGraphParams } from './graph-canvas';

/** The canvas's own search is off here: the bar's search narrows the events. */
const noSearch = () => {};

export function EventsGraph({
  rows,
  focusUri,
  onPick,
}: {
  /** The events the view holds, newest first. */
  rows: PlatformEvent[];
  /** The open event: the graph centres on it. */
  focusUri: string | null;
  /** A process clicked, by IRI. */
  onPick: (uri: string) => void;
}) {
  const { params, onParamChange, onSwitchView, onResetParams } = useGraphParams();
  const [graphFilters, setGraphFilters] = useState<GraphFilters>(emptyFilters);

  const model = useMemo(
    () => buildEventGraphModel(rows, graphFilters, { focusUri, processCount: params.processCount }),
    [rows, graphFilters, focusUri, params.processCount],
  );
  const drawn = model.nodes.filter((node) => node.isProcess).length;
  const t = useTranslations('activity.graph');
  const tc = useTranslations('common');

  return (
    <div className="activity-graph-view" aria-label={tc('graph')} data-activity-graph="">
      <div className="activity-graph-canvas">
        <EventGraphCanvas
          model={model}
          params={params}
          filters={graphFilters}
          searchValue=""
          onParamChange={onParamChange}
          onSwitchView={onSwitchView}
          onResetParams={onResetParams}
          onFiltersChange={setGraphFilters}
          onSearchChange={noSearch}
          onPickProcess={onPick}
          toolbar={false}
          slicer="top"
        />
      </div>
      <span className="activity-graph-count" data-graph-count="">
        {t('count', { drawn, matched: model.matchedProcessCount, rows: rows.length })}
      </span>
    </div>
  );
}
