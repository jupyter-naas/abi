'use client';

/**
 * The Knowledge graph's Knowledge tab: the graphs the page lists (after the sidebar's
 * filters) as one: their names (five, then See more), then their knowledge universe on the
 * left and their composition on the right.
 */
import { useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { useTranslations } from 'next-intl';
import { Notice } from '@/components/ui/notice';
import { useClassBuckets } from '@/hooks/use-class-buckets';
import { graphModule, type ExplorerClass, type ExplorerOverview, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { GraphKnowledgeComposition } from './graph-knowledge-composition';
import { OTHER_WORKSPACE, THIS_WORKSPACE, type GraphRecord } from './graphs-database';
import '@/components/ontology/ontology-page.css';
import './graph-explorer.css';

function LoadingUniverse() {
  const t = useTranslations('graph.graphsKnowledge');
  return <p className="ontology-dashboard-empty">{t('loadingUniverse')}</p>;
}

const GraphKnowledgeUniverse = dynamic(() => import('./graph-knowledge-universe'), {
  ssr: false,
  loading: () => <LoadingUniverse />,
});

/** The graphs named under the title before "See more", and how many more each click shows. */
export const GRAPHS_SHOWN = 5;
export const GRAPHS_MORE = 10;

/**
 * A graph's name under the title: its IRI and where it comes from on hover. `owner`: its owner
 * workspace as the page names it (the record's own markers name none).
 */
export function graphHint(record: GraphRecord, owner: string | null = record.owner === THIS_WORKSPACE || record.owner === OTHER_WORKSPACE ? null : record.owner): string {
  const from = graphModule(record.uri, owner) ?? (record.role !== 'unknown' ? record.role : null);
  return from ? `${record.uri}\n${from}` : record.uri;
}

export function GraphsKnowledge({
  target,
  graphs,
  records,
  overview,
  overviewError,
  classes,
  onOpenClass,
  onOpenInstances,
  onOpenGraph,
}: {
  target: KnowledgeGraphTarget;
  /** The sidebar's graphs; none is every graph. */
  graphs: string[];
  /** The graphs listed (their IRIs and figures). */
  records: GraphRecord[];
  overview: ExplorerOverview | null;
  overviewError?: string | null;
  /** The catalog's classes, with their superclasses: labels and BFO buckets. */
  classes: ExplorerClass[];
  /** A class: its instances across these graphs. */
  onOpenClass: (classUri: string) => void;
  /** The Instances tab (a category, the clusters, the network, picked individuals). */
  onOpenInstances: () => void;
  /** A graph named under the title: its own page (the sidebar then picks it). */
  onOpenGraph?: (uri: string) => void;
}) {
  const t = useTranslations('graph.graphsKnowledge');
  const tGraphs = useTranslations('graph.graphsDatabase');
  const tc = useTranslations('common');
  const hint = (record: GraphRecord) =>
    graphHint(record, record.owner === THIS_WORKSPACE ? tc('thisWorkspace') : record.owner === OTHER_WORKSPACE ? tGraphs('otherWorkspace') : record.owner);
  const [shown, setShown] = useState(GRAPHS_SHOWN);
  const workspaceId = target.scope === 'workspace' ? target.workspaceId : null;
  const { bucketOf } = useClassBuckets(workspaceId, classes);
  const labels = useMemo(() => new Map(classes.map((item) => [item.uri, item.label])), [classes]);
  return (
    <div className="ontology-page-panel graph-overview-panel graphs-knowledge" data-graphs-knowledge="">
      <div className="ontology-page-heading">
        <p className="ontology-page-heading-description graphs-knowledge-names" aria-label={t('graphs')}>
          {records.slice(0, shown).map((record, index) => (
            <span key={record.uri}>
              {index ? <span aria-hidden="true"> · </span> : null}
              {onOpenGraph ? (
                <button type="button" className="graphs-knowledge-name" title={hint(record)} onClick={() => onOpenGraph(record.uri)}>
                  {record.label}
                </button>
              ) : (
                <span title={hint(record)}>{record.label}</span>
              )}
            </span>
          ))}
          {records.length > shown ? (
            <button type="button" className="graphs-knowledge-more" onClick={() => setShown(shown + GRAPHS_MORE)}>
              {t('seeMore', { next: Math.min(GRAPHS_MORE, records.length - shown), count: records.length - shown })}
            </button>
          ) : null}
        </p>
      </div>
      {overviewError ? <Notice tone="error">{overviewError}</Notice> : null}
      {overview ? (
        <div className="graph-overview-knowledge">
          <section className="graph-overview-section" aria-label={t('universe')}>
            <GraphKnowledgeUniverse overview={overview} labels={labels} bucketOf={bucketOf} onOpenClass={onOpenClass} />
          </section>
          <section className="graph-overview-composition" aria-label={t('composition')}>
            <GraphKnowledgeComposition
              target={target}
              graphUri={graphs}
              overview={overview}
              labels={labels}
              bucketOf={bucketOf}
              onOpenBucket={onOpenInstances}
              onOpenClass={onOpenClass}
              onOpenClusters={onOpenInstances}
              onOpenIndividuals={onOpenInstances}
              onOpenNetwork={onOpenInstances}
              onExploreIndividuals={onOpenInstances}
            />
          </section>
        </div>
      ) : (
        <p className="ontology-dashboard-empty">{t('loading')}</p>
      )}
    </div>
  );
}
