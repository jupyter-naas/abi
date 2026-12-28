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
import { useFormatter, useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { BFO_BUCKET_DEFS, bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import type { ExplorerOverview, KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { bucketDistribution } from '@/lib/graph-exploration';
import { GraphCompositionDetail, type CompositionDetail } from './graph-composition-detail';

/** A bucket's classes, as many as one read takes. */
const CLASS_URIS_LIMIT = 500;

const TOP = 50;
const ACCENT = 'var(--workspace-accent, var(--color-primary))';

export type CompositionSet = 'buckets' | 'classes' | 'relations';
/** The chart's groups; their names are the catalog's (`graph.graphKnowledgeComposition.sets`). */
export const COMPOSITION_SETS: CompositionSet[] = ['buckets', 'classes', 'relations'];

type Bar = { key: string; name: string; title?: string; count: number; color: string; border: string; onOpen?: () => void; action?: string };

/** One group of the chart: its name, a way to its view, its bars (the widest is the largest). */
function BarsGroup({ id, title, open, openLabel, bars, total, noun, empty }: {
  id: string;
  title: string;
  open?: () => void;
  openLabel?: string;
  bars: Bar[];
  /** What the percentages are of. */
  total: number;
  noun: 'instances' | 'relations';
  empty?: ReactNode;
}) {
  const t = useTranslations('graph.graphKnowledgeComposition');
  const format = useFormatter();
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
            <span className="graph-composition-sum" title={t('sumTitle', { count: sum, unit: noun })}>
              {format.number(sum)}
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
            const share = t('share', { count: bar.count, share: total ? bar.count / total : 0 });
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
                  <button type="button" className="ontology-bfo-bucket-row-button" aria-label={t('barAction', { name: bar.name, share, unit: noun, action: bar.action ?? '' })} onClick={bar.onOpen}>
                    {body}
                  </button>
                ) : (
                  <div className="ontology-bfo-bucket-row-button graph-composition-static" aria-label={t('bar', { name: bar.name, share, unit: noun })}>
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
}) {
  const t = useTranslations('graph.graphKnowledgeComposition');
  const tc = useTranslations('common');
  const text = useText();
  const [detail, setDetail] = useState<CompositionDetail | null>(null);
  // As an ontology's "To complete": every group shows while no filter is on; a filter keeps its groups.
  const [active, setActive] = useState<CompositionSet[]>([]);
  const toggle = (id: CompositionSet) => setActive((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));
  const shown: CompositionSet[] = active.length ? active : COMPOSITION_SETS;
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
    <article className="ontology-hierarchy-bfo-card graph-composition" aria-label={t('label')}>
      <div className="ontology-hierarchy-gap-quick graph-composition-filters" role="group" aria-label={t('dataShown')}>
        {COMPOSITION_SETS.map((set) => {
          const count = sizes[set];
          const on = active.includes(set);
          return (
            <button key={set} type="button" className="ontology-quick-filter" aria-pressed={on} disabled={count === 0 && !on} onClick={() => toggle(set)}>
              {t(`sets.${set}`)}
            </button>
          );
        })}
      </div>
      <div className="graph-composition-scroll">
        {shown.includes('buckets') ? (
          <BarsGroup
            id="graph-composition-buckets"
            title={t('sets.buckets')}
            open={onOpenClusters}
            openLabel={t('openClusters')}
            total={individuals}
            noun="instances"
            bars={buckets.map(({ bucket, count }) => ({
              key: bucket.type,
              name: bfoBucketName(bucket, text),
              title: text(bucket.description),
              count,
              color: bucket.color,
              border: bucket.border,
              onOpen: count
                ? () =>
                    setDetail({
                      key: bucket.type,
                      name: bfoBucketName(bucket, text),
                      count,
                      unit: 'instances',
                      color: bucket.color,
                      border: bucket.border,
                      classUris: overview.classes
                        .filter((item) => item.count > 0 && bucketOf(item.uri).type === bucket.type)
                        .map((item) => item.uri)
                        .slice(0, CLASS_URIS_LIMIT),
                      openLabel: t('openItsClusters'),
                      onOpenGraph: () => onOpenBucket(bucket.type),
                    })
                : undefined,
              action: t('showInstances'),
            }))}
            empty={<p className="graph-browser-muted">{tc('counting')}</p>}
          />
        ) : null}
        {shown.includes('classes') ? (
          <BarsGroup
            id="graph-composition-classes"
            title={tc('classes')}
            open={onOpenIndividuals}
            openLabel={t('openInstances')}
            total={individuals}
            noun="instances"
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
                    unit: 'instances',
                    color: bucket.color,
                    border: bucket.border,
                    classUris: [item.uri],
                    openLabel: t('exploreInGraph'),
                    onOpenGraph: () => onOpenClass(item.uri),
                  }),
                action: t('showInstances'),
              };
            })}
            empty={<p className="graph-browser-muted">{tc('counting')}</p>}
          />
        ) : null}
        {shown.includes('relations') ? (
          <BarsGroup
            id="graph-composition-relations"
            title={t('sets.relations')}
            open={onOpenNetwork}
            openLabel={t('openGraphs')}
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
                  unit: 'relations',
                  color: ACCENT,
                  border: ACCENT,
                  classUris: [],
                  predicate: item.uri,
                  openLabel: t('openInGraphs'),
                  onOpenGraph: onOpenNetwork,
                }),
              action: t('showLinkedFrom'),
            }))}
            empty={
              <p className="graph-browser-muted">{relations === null ? t('relationsPending') : t('noRelations')}</p>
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
