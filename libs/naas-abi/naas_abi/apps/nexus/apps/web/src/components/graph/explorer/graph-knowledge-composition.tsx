'use client';

/**
 * Overview › composition (#2024): what the graph is made of, from the counts the read model
 * already holds (no query on opening), in one chart beside the knowledge universe: BFO 7
 * buckets, classes and relation types, each in a group of its own down the chart. As an
 * ontology's "To complete", all show until a filter keeps some, drawn as the ontology's BFO 7 buckets bars. A bar opens
 * its individuals in a dialog, and from there the graph (a bucket's clusters, a class or a
 * relationship in Explore).
 */
import { useMemo, useState, type ReactNode } from 'react';
import { ArrowRight } from 'lucide-react';
import { BFO_BUCKET_DEFS, bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import type { ExplorerOverview, KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { bucketDistribution } from '@/lib/graph-exploration';
import { GraphCompositionDetail, type CompositionDetail } from './graph-composition-detail';

/** A bucket's classes, as many as one read takes. */
const CLASS_URIS_LIMIT = 500;

const TOP = 50;
const ACCENT = 'var(--workspace-accent, var(--color-primary))';

export type CompositionSet = 'buckets' | 'classes' | 'relations';
export const COMPOSITION_SETS: Array<{ id: CompositionSet; label: string }> = [
  { id: 'buckets', label: 'BFO 7 buckets' },
  { id: 'classes', label: 'Classes' },
  { id: 'relations', label: 'Relationships' },
];

type Bar = { key: string; name: string; title?: string; count: number; color: string; border: string; onOpen?: () => void; action?: string };

const percent = (count: number, total: number) => (total ? Math.round((count / total) * 100) : 0);

/** One group of the chart: its name, a way to its view, its bars (the widest is the largest). */
function BarsGroup({ id, title, open, openLabel, bars, total, noun, empty }: {
  id: string;
  title: string;
  open?: () => void;
  openLabel?: string;
  bars: Bar[];
  /** What the percentages are of. */
  total: number;
  noun: string;
  empty?: ReactNode;
}) {
  const widest = Math.max(1, ...bars.map((bar) => bar.count));
  const sum = bars.reduce((total, bar) => total + bar.count, 0);
  return (
    <section className="graph-composition-group" aria-labelledby={id}>
      <div className="ontology-bfo-buckets-head">
        <div className="graph-composition-group-head">
          <h3 id={id} className="ontology-class-heading graph-composition-group-title">
            {title}
          </h3>
          {bars.length ? (
            <span className="graph-composition-sum" title={`${sum.toLocaleString()} ${noun} in the bars below`}>
              {sum.toLocaleString()}
            </span>
          ) : null}
        </div>
        {open ? (
          <button type="button" className="ontology-open-view" aria-label={openLabel} title={openLabel} onClick={open}>
            <ArrowRight size={12} aria-hidden />
          </button>
        ) : null}
      </div>
      {bars.length ? (
        <ul className="ontology-metadata-kind-bars">
          {bars.map((bar) => {
            const share = `${bar.count.toLocaleString()} (${percent(bar.count, total)}%)`;
            const body = (
              <>
                <div className="ontology-metadata-kind-head">
                  <span className="ontology-metadata-kind-name ontology-bfo-bucket-title" title={bar.title}>
                    <span className="ontology-bfo-bucket-swatch" aria-hidden style={{ backgroundColor: bar.color, borderColor: bar.border }} />
                    {bar.name}
                  </span>
                  <span className="ontology-metadata-kind-pct">{share}</span>
                </div>
                <div className="ontology-bfo-bucket-bar-track" aria-hidden>
                  <div className="ontology-bfo-bucket-bar-fill" style={{ width: `${(bar.count / widest) * 100}%`, backgroundColor: bar.color, borderColor: bar.border }} />
                </div>
              </>
            );
            return (
              <li key={bar.key}>
                {bar.onOpen ? (
                  <button type="button" className="ontology-bfo-bucket-row-button" aria-label={`${bar.name}: ${share} of ${noun}. ${bar.action}`} onClick={bar.onOpen}>
                    {body}
                  </button>
                ) : (
                  <div className="ontology-bfo-bucket-row-button graph-composition-static" aria-label={`${bar.name}: ${share} of ${noun}`}>
                    {body}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      ) : (
        empty
      )}
    </section>
  );
}

export function GraphKnowledgeComposition({
  target,
  graphUri,
  overview,
  labels,
  bucketOf,
  onOpenBucket,
  onOpenClass,
  onOpenClusters,
  onOpenIndividuals,
  onOpenNetwork,
  onExploreIndividuals,
  onOpenIndividual,
  titled = true,
}: {
  target: KnowledgeGraphTarget;
  /** One graph, or several (the Knowledge graph's Knowledge tab; none: every graph). */
  graphUri: string | string[];
  overview: ExplorerOverview;
  labels: Map<string, string>;
  bucketOf: (classUri: string) => BfoBucketDef;
  onOpenBucket: (bucketType: string) => void;
  onOpenClass: (classUri: string) => void;
  onOpenClusters: () => void;
  onOpenIndividuals: () => void;
  onOpenNetwork: () => void;
  /** Explore seeded with individuals. */
  onExploreIndividuals: (uris: string[]) => void;
  /** An individual's own page; none on the platform. */
  onOpenIndividual?: (uri: string) => void;
  /** Its "Composition" title; the Knowledge tab shows none. */
  titled?: boolean;
}) {
  const [detail, setDetail] = useState<CompositionDetail | null>(null);
  // As an ontology's "To complete": every group shows while no filter is on; a filter keeps its groups.
  const [active, setActive] = useState<CompositionSet[]>([]);
  const toggle = (id: CompositionSet) => setActive((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));
  const shown: CompositionSet[] = active.length ? active : COMPOSITION_SETS.map((set) => set.id);
  const individuals = useMemo(() => overview.classes.reduce((sum, item) => sum + Math.max(0, item.count), 0), [overview.classes]);
  const buckets = useMemo(() => {
    const counted = new Map(bucketDistribution(overview.classes, bucketOf).map((entry) => [entry.bucket.type, entry.count]));
    // The seven buckets always, as on an ontology; Entity and Unknown only when some class falls there.
    return BFO_BUCKET_DEFS.filter((bucket) => (bucket.type !== 'Unknown' && bucket.type !== 'Entity') || (counted.get(bucket.type) ?? 0) > 0)
      .map((bucket) => ({ bucket, count: counted.get(bucket.type) ?? 0 }))
      .sort((a, b) => b.count - a.count);
  }, [overview.classes, bucketOf]);
  const classes = useMemo(() => overview.classes.filter((item) => item.count > 0).sort((a, b) => b.count - a.count).slice(0, TOP), [overview.classes]);
  const relations = overview.relation_types ?? null;
  const relationTotal = (relations ?? []).reduce((sum, item) => sum + item.count, 0);
  /** How many bars each group draws. */
  const sizes: Record<CompositionSet, number> = { buckets: buckets.length, classes: classes.length, relations: Math.min(TOP, (relations ?? []).length) };

  return (
    <article className="ontology-hierarchy-bfo-card graph-composition" aria-label="Composition">
      {titled ? (
        <div className="ontology-bfo-buckets-head">
          <h2 className="ontology-viz-title">
            Composition
          </h2>
        </div>
      ) : null}
      <div className="ontology-hierarchy-gap-quick graph-composition-filters" role="group" aria-label="Data shown">
        {COMPOSITION_SETS.map((set) => {
          const count = sizes[set.id];
          const on = active.includes(set.id);
          return (
            <button key={set.id} type="button" className="ontology-quick-filter" aria-pressed={on} disabled={count === 0 && !on} onClick={() => toggle(set.id)}>
              {set.label}
            </button>
          );
        })}
      </div>
      <div className="graph-composition-scroll">
        {shown.includes('buckets') ? (
          <BarsGroup
            id="graph-composition-buckets"
            title="BFO 7 buckets"
            open={onOpenClusters}
            openLabel="Open Clusters"
            total={individuals}
            noun="individuals"
            bars={buckets.map(({ bucket, count }) => ({
              key: bucket.type,
              name: bfoBucketName(bucket),
              title: bucket.description,
              count,
              color: bucket.color,
              border: bucket.border,
              onOpen: count
                ? () =>
                    setDetail({
                      key: bucket.type,
                      name: bfoBucketName(bucket),
                      count,
                      noun: 'individuals',
                      color: bucket.color,
                      border: bucket.border,
                      classUris: overview.classes
                        .filter((item) => item.count > 0 && bucketOf(item.uri).type === bucket.type)
                        .map((item) => item.uri)
                        .slice(0, CLASS_URIS_LIMIT),
                      openLabel: 'Open its clusters',
                      onOpenGraph: () => onOpenBucket(bucket.type),
                    })
                : undefined,
              action: 'Show its individuals',
            }))}
            empty={<p className="graph-browser-muted">Counting…</p>}
          />
        ) : null}
        {shown.includes('classes') ? (
          <BarsGroup
            id="graph-composition-classes"
            title="Classes"
            open={onOpenIndividuals}
            openLabel="Open Individuals"
            total={individuals}
            noun="individuals"
            bars={classes.map((item) => {
              const bucket = bucketOf(item.uri);
              return {
                key: item.uri,
                name: labels.get(item.uri) || item.label,
                title: item.uri,
                count: item.count,
                color: bucket.color,
                border: bucket.border,
                onOpen: () =>
                  setDetail({
                    key: item.uri,
                    name: labels.get(item.uri) || item.label,
                    count: item.count,
                    noun: 'individuals',
                    color: bucket.color,
                    border: bucket.border,
                    classUris: [item.uri],
                    openLabel: 'Explore in the graph',
                    onOpenGraph: () => onOpenClass(item.uri),
                  }),
                action: 'Show its individuals',
              };
            })}
            empty={<p className="graph-browser-muted">Counting…</p>}
          />
        ) : null}
        {shown.includes('relations') ? (
          <BarsGroup
            id="graph-composition-relations"
            title="Relationships"
            open={onOpenNetwork}
            openLabel="Open Graphs"
            total={relationTotal}
            noun="relations"
            bars={(relations ?? []).slice(0, TOP).map((item) => ({
              key: item.uri,
              name: item.label,
              title: item.uri,
              count: item.count,
              color: ACCENT,
              border: ACCENT,
              onOpen: () =>
                setDetail({
                  key: item.uri,
                  name: item.label,
                  count: item.count,
                  noun: 'relations',
                  color: ACCENT,
                  border: ACCENT,
                  classUris: [],
                  predicate: item.uri,
                  openLabel: 'Open in Graphs',
                  onOpenGraph: onOpenNetwork,
                }),
              action: 'Show the individuals it links from',
            }))}
            empty={
              <p className="graph-browser-muted">{relations === null ? 'Computed with this graph’s next count refresh.' : 'No relation between individuals.'}</p>
            }
          />
        ) : null}
      </div>
      {detail ? (
        <GraphCompositionDetail target={target} graphUri={graphUri} detail={detail} onClose={() => setDetail(null)} onExploreIndividuals={onExploreIndividuals} onOpenIndividual={onOpenIndividual} />
      ) : null}
    </article>
  );
}
