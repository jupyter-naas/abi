'use client';

/**
 * The Knowledge graph's Knowledge tab: the graphs the page lists (after the sidebar's
 * filters) as one, laid out as a graph's Overview (`graph-tabs-page.tsx`): their name
 * ("n Graphs"), their IRIs, the triples and individuals they hold added up, then their
 * knowledge universe on the left and their composition on the right.
 */
import { useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { GraphStar } from 'lucide-react';
import { Notice } from '@/components/ui/notice';
import { useClassBuckets } from '@/hooks/use-class-buckets';
import { graphModule, type ExplorerClass, type ExplorerOverview, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { GraphKnowledgeComposition } from './graph-knowledge-composition';
import type { GraphRecord } from './graphs-database';
import '@/components/ontology/ontology-page.css';
import './graph-explorer.css';

const GraphKnowledgeUniverse = dynamic(() => import('./graph-knowledge-universe'), {
  ssr: false,
  loading: () => <p className="ontology-dashboard-empty">Loading the knowledge universe…</p>,
});

/** The heading's figures: each graph's triples and individuals, added up (a graph still
 *  counted adds nothing). */
export function graphsKnowledgeBadges(records: GraphRecord[]) {
  const total = (pick: (record: GraphRecord) => number | null) =>
    records.reduce<number | null>((sum, record) => (pick(record) == null ? sum : (sum ?? 0) + (pick(record) ?? 0)), null);
  return [
    { key: 'triples', value: total((r) => r.triples), unit: 'triples', title: "The graphs' stored triples, added up." },
    { key: 'instances', value: total((r) => r.instances), unit: 'individuals', title: "Each graph's individuals, added up: one in two graphs counts twice." },
  ].filter((badge): badge is { key: string; value: number; unit: string; title: string } => badge.value != null);
}

/** The graphs named under the title before "See more", and how many more each click shows. */
export const GRAPHS_SHOWN = 5;
export const GRAPHS_MORE = 10;

/** A graph's name under the title: its IRI and where it comes from on hover. */
export function graphHint(record: GraphRecord): string {
  const from = graphModule(record.uri, record.owner) ?? (record.role !== 'unknown' ? record.role : null);
  return from ? `${record.uri}\n${from}` : record.uri;
}

export const graphsTitle = (count: number) => `${count.toLocaleString()} ${count === 1 ? 'Graph' : 'Graphs'}`;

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
  const [shown, setShown] = useState(GRAPHS_SHOWN);
  const workspaceId = target.scope === 'workspace' ? target.workspaceId : null;
  const { bucketOf } = useClassBuckets(workspaceId, classes);
  const labels = useMemo(() => new Map(classes.map((item) => [item.uri, item.label])), [classes]);
  return (
    <div className="ontology-page-panel graph-overview-panel graphs-knowledge" data-graphs-knowledge="">
      <div className="ontology-page-heading">
        <div className="ontology-page-heading-top">
          <GraphStar size={28} className="ontology-page-title-icon" aria-hidden />
          <h2 className="min-w-0 truncate text-lg font-semibold text-foreground">{graphsTitle(records.length)}</h2>
          {graphsKnowledgeBadges(records).map((badge) => (
            <span key={badge.key} className="graph-composition-sum graph-heading-badge" title={badge.title}>
              {badge.value.toLocaleString()} {badge.unit}
            </span>
          ))}
        </div>
        <p className="ontology-page-heading-description graphs-knowledge-names" aria-label="The graphs">
          {records.slice(0, shown).map((record, index) => (
            <span key={record.uri}>
              {index ? <span aria-hidden="true"> · </span> : null}
              {onOpenGraph ? (
                <button type="button" className="graphs-knowledge-name" title={graphHint(record)} onClick={() => onOpenGraph(record.uri)}>
                  {record.label}
                </button>
              ) : (
                <span title={graphHint(record)}>{record.label}</span>
              )}
            </span>
          ))}
          {records.length > shown ? (
            <button type="button" className="graphs-knowledge-more" onClick={() => setShown(shown + GRAPHS_MORE)}>
              See more ({Math.min(GRAPHS_MORE, records.length - shown)} of {(records.length - shown).toLocaleString()})
            </button>
          ) : null}
        </p>
      </div>
      {overviewError ? <Notice tone="error">{overviewError}</Notice> : null}
      {overview ? (
        <div className="graph-overview-knowledge">
          <section className="graph-overview-section" aria-label="Knowledge universe">
            <GraphKnowledgeUniverse overview={overview} labels={labels} bucketOf={bucketOf} onOpenClass={onOpenClass} titled={false} />
          </section>
          <section className="graph-overview-composition" aria-label="Knowledge composition">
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
              titled={false}
            />
          </section>
        </div>
      ) : (
        <p className="ontology-dashboard-empty">Loading the knowledge of these graphs…</p>
      )}
    </div>
  );
}
