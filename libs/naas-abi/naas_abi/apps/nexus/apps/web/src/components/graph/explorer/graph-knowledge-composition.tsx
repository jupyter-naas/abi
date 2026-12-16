'use client';

/**
 * Overview › Knowledge composition (#2024): what the graph is made of, from the counts the
 * read model already holds (no query on opening): individuals by BFO category and by class,
 * the main relation types. A category opens its clusters, a class its individuals in Explore.
 */
import { useMemo } from 'react';
import type { BfoBucketDef } from '@/lib/bfo-buckets';
import type { ExplorerOverview } from '@/lib/graph-explorer';
import { bucketDistribution } from '@/lib/graph-exploration';

const TOP = 10;

function Bar({ value, max, color }: { value: number; max: number; color: string }) {
  return (
    <span className="graph-composition-bar" aria-hidden>
      <span style={{ width: `${Math.max(2, (value / Math.max(max, 1)) * 100)}%`, background: color }} />
    </span>
  );
}

export function GraphKnowledgeComposition({
  overview,
  labels,
  bucketOf,
  onOpenBucket,
  onOpenClass,
}: {
  overview: ExplorerOverview;
  labels: Map<string, string>;
  bucketOf: (classUri: string) => BfoBucketDef;
  onOpenBucket: (bucketType: string) => void;
  onOpenClass: (classUri: string) => void;
}) {
  const buckets = useMemo(() => bucketDistribution(overview.classes, bucketOf), [overview.classes, bucketOf]);
  const classes = useMemo(() => overview.classes.filter((item) => item.count > 0).sort((a, b) => b.count - a.count).slice(0, TOP), [overview.classes]);
  const relations = overview.relation_types ?? null;
  const links = overview.class_links ?? null;
  const crossLinks = links ? links.filter((link) => link.source !== link.target).length : null;

  return (
    <section className="graph-composition" aria-label="Knowledge composition">
      <div className="graph-composition-card">
        <h3>By BFO category</h3>
        {buckets.length ? (
          <ul>
            {buckets.map(({ bucket, count, classes: n }) => (
              <li key={bucket.type}>
                <button type="button" onClick={() => onOpenBucket(bucket.type)} title={`${n} classes. Open its clusters.`}>
                  <span className="graph-composition-name">
                    <span className="graph-check-swatch" style={{ background: bucket.color }} />
                    {bucket.label === bucket.type ? bucket.type : `${bucket.label} · ${bucket.type}`}
                  </span>
                  <Bar value={count} max={buckets[0].count} color={bucket.color} />
                  <span className="graph-check-count">{count.toLocaleString()}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="graph-browser-muted">Counting…</p>
        )}
      </div>
      <div className="graph-composition-card">
        <h3>Largest classes</h3>
        {classes.length ? (
          <ul>
            {classes.map((item) => {
              const bucket = bucketOf(item.uri);
              return (
                <li key={item.uri}>
                  <button type="button" onClick={() => onOpenClass(item.uri)} title={`${item.uri}\nExplore its individuals.`}>
                    <span className="graph-composition-name">
                      <span className="graph-check-swatch" style={{ background: bucket.color }} />
                      {labels.get(item.uri) || item.label}
                    </span>
                    <Bar value={item.count} max={classes[0].count} color={bucket.color} />
                    <span className="graph-check-count">{item.count.toLocaleString()}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="graph-browser-muted">Counting…</p>
        )}
      </div>
      <div className="graph-composition-card">
        <h3>Main relation types</h3>
        {relations === null ? (
          <p className="graph-browser-muted">Computed with this graph&apos;s next count refresh.</p>
        ) : relations.length ? (
          <ul>
            {relations.slice(0, TOP).map((item) => (
              <li key={item.uri}>
                <div className="graph-composition-row" title={item.uri}>
                  <span className="graph-composition-name">{item.label}</span>
                  <Bar value={item.count} max={relations[0].count} color="var(--workspace-accent, var(--color-primary))" />
                  <span className="graph-check-count">{item.count.toLocaleString()}</span>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="graph-browser-muted">No relation between individuals.</p>
        )}
        {crossLinks !== null ? (
          <p className="graph-composition-note">
            {crossLinks.toLocaleString()} {crossLinks === 1 ? 'pair' : 'pairs'} of linked classes.
          </p>
        ) : null}
      </div>
    </section>
  );
}
