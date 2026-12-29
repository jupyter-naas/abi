'use client';

/**
 * Timeline's network (#2028): the individuals a date or a period keeps, with what they are linked
 * to. A neighbour its dates rule out is left out, one without a date stays and is drawn as
 * undated: nothing is said to be active, or over, for want of a date.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { failureText, msg, useText, type Text } from '@/i18n/message';
import type { BfoBucketDef } from '@/lib/bfo-buckets';
import { CARD_BOX, forceLayout, separateBoxes } from '@/lib/graph-exploration';
import { isShown, temporalNetwork, type NetworkAnswer, type Standing, type TimelineAnswer, type TimelineItem } from '@/lib/graph-timeline';
import { GraphFlowCanvas, type CanvasEdge, type CanvasNode } from './graph-flow-canvas';
import type { TimelinePages } from './use-timeline-pages';
import type { ReadExplorer } from './use-explorer-read';

const STANDINGS: Standing[] = ['in', 'maybe', 'undated'];

export function GraphTimelineNetwork({
  read,
  kept,
  placed,
  hidden,
  bucketOf,
  labels,
  selected,
  onSelect,
}: {
  read: ReadExplorer;
  /** The first page of what the period keeps. */
  kept: TimelinePages;
  /** The period, and the dates that place the individuals in it: the same for the neighbours. */
  placed: { own_dates: boolean; from_date?: string; to_date?: string };
  hidden: string[];
  bucketOf: (classUri: string) => BfoBucketDef;
  labels: Map<string, string>;
  selected: string | null;
  onSelect: (item: TimelineItem | null) => void;
}) {
  const t = useTranslations('graph.timelineMode');
  const text = useText();
  const own = placed.own_dates;
  const standingLabel = useCallback((standing: Standing) => t(`standing.${standing === 'undated' && !own ? 'noRegion' : standing}`), [t, own]);
  const [found, setFound] = useState<{ answer: NetworkAnswer; neighbours: TimelineItem[] } | null>(null);
  const [error, setError] = useState<Text | null>(null);
  const seeds = kept.items;
  useEffect(() => {
    setFound(null);
    setError(null);
    if (!seeds.length) return;
    const controller = new AbortController();
    const load = async () => {
      const uris = seeds.map((item) => item.uri);
      const answer = await read<NetworkAnswer>('network', { instance_uris: uris, limit: uris.length }, controller.signal);
      const others = [...new Set(answer.neighbors.filter((item) => isShown(item, hidden, bucketOf)).map((item) => item.uri))].filter((uri) => !uris.includes(uri));
      const dated = others.length ? await read<TimelineAnswer>('timeline', { ...placed, instance_uris: others }, controller.signal) : null;
      if (!controller.signal.aborted) setFound({ answer, neighbours: dated?.items ?? [] });
    };
    load().catch((reason) => {
      if (!controller.signal.aborted) setError(failureText(reason, msg('graph.timelineMode.failed')));
    });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `seeds` is new with each period and with each class hidden
  }, [read, seeds]);

  const items = useMemo(() => new Map([...(found?.neighbours ?? []), ...seeds].map((item) => [item.uri, item])), [found, seeds]);
  const network = useMemo(() => found && temporalNetwork(items, found.answer, hidden, bucketOf), [found, items, hidden, bucketOf]);
  const edges = useMemo<CanvasEdge[]>(
    () => (network?.relations ?? []).map((item) => ({ id: `${item.source}|${item.predicate}|${item.target}`, source: item.source, target: item.target, label: item.label })),
    [network],
  );
  const positions = useMemo(
    () => separateBoxes(forceLayout((network?.nodes ?? []).map((node) => node.uri), edges, { spacing: 210 }), CARD_BOX),
    [network, edges],
  );
  const nodes = useMemo<CanvasNode[]>(
    () =>
      (network?.nodes ?? []).map((node) => {
        const bucket = bucketOf(node.class_uri ?? '');
        const detail = [labels.get(node.class_uri ?? '') || node.class_label, node.standing === 'in' ? '' : standingLabel(node.standing)].filter(Boolean).join(' · ');
        return { id: node.uri, label: node.label || node.uri, detail, image: node.image, color: bucket.color, border: bucket.border, outline: node.standing === 'in' ? undefined : node.standing };
      }),
    [network, bucketOf, labels, standingLabel],
  );

  const failed = kept.error ?? error;
  if (failed) return <Notice tone="error">{text(failed)}</Notice>;
  if (kept.loading || (seeds.length && !network)) return <Loading label={t('loading')} />;
  if (!network?.nodes.length) return <p className="ontology-dashboard-state graph-paths-empty">{t('noneInPeriod')}</p>;
  const notices = [
    kept.hasMore ? t('networkCut', { count: seeds.length }) : '',
    found?.answer.relations_truncated ? t('relationsCut', { count: found.answer.relations.length }) : '',
    network.out ? t('leftOut', { count: network.out }) : '',
  ].filter(Boolean);
  return (
    <>
      {notices.length ? (
        <p className="graph-workspace-notice" role="status">
          {notices.join(' ')}
        </p>
      ) : null}
      <div className="graph-workspace-canvas">
        <GraphFlowCanvas
          nodes={nodes}
          edges={edges}
          positions={positions}
          selectedId={selected}
          showEdgeLabels={false}
          fitKey={`${JSON.stringify(placed)}:${nodes.length}`}
          onSelect={(id) => onSelect((id && items.get(id)) || null)}
          ariaLabel={t('views.network')}
        />
      </div>
      <ul className="graph-workspace-legend graph-timeline-legend">
        {STANDINGS.map((standing) => (
          <li key={standing}>
            <span data-outline={standing} />
            {standingLabel(standing)}
          </li>
        ))}
      </ul>
    </>
  );
}
