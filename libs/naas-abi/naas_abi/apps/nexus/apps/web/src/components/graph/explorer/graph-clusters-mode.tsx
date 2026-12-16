'use client';

/**
 * Network › Clusters (#2026): the graph's structure without its individuals. Its classes
 * grouped by BFO category (or one cluster per class, within a category after a drill-down),
 * sized by their individuals, with the relations between groups summed from the read model's
 * class links. Every cluster is a real group: nothing is computed by a community algorithm.
 */
import { useMemo, useState } from 'react';
import { ArrowLeft } from 'lucide-react';
import { Notice } from '@/components/ui/notice';
import { Tabs } from '@/components/ui/tabs';
import type { BfoBucketDef } from '@/lib/bfo-buckets';
import type { ExplorerOverview } from '@/lib/graph-explorer';
import { bucketByType, clusterGraph, forceLayout, type ClusterGrouping } from '@/lib/graph-exploration';
import { GraphFlowCanvas } from './graph-flow-canvas';

export function GraphClustersMode({
  overview,
  labels,
  bucketOf,
  onExploreClass,
  initialWithin = null,
}: {
  overview: ExplorerOverview | null;
  /** A BFO category to open on (from the Overview's composition). */
  initialWithin?: string | null;
  labels: Map<string, string>;
  bucketOf: (classUri: string) => BfoBucketDef;
  onExploreClass: (classUri: string) => void;
}) {
  const [grouping, setGrouping] = useState<ClusterGrouping>('bucket');
  const [within, setWithin] = useState<string | null>(initialWithin);
  const [selected, setSelected] = useState<string | null>(null);
  const [minWeight, setMinWeight] = useState(1);
  const classes = useMemo(() => overview?.classes ?? [], [overview]);
  const links = overview?.class_links;
  const model = useMemo(() => clusterGraph(classes, links, bucketOf, labels, within ? 'class' : grouping, within), [classes, links, bucketOf, labels, grouping, within]);
  const shownLinks = useMemo(() => model.links.filter((link) => link.count >= minWeight), [model.links, minWeight]);
  const heaviest = model.clusters[0]?.count ?? 1;
  const maxLink = model.links[0]?.count ?? 1;
  const positions = useMemo(
    () => forceLayout(model.clusters.map((cluster) => cluster.id), shownLinks.map((link) => ({ ...link, weight: link.count })), { spacing: model.clusters.length > 40 ? 170 : 260 }),
    [model.clusters, shownLinks],
  );
  const cluster = model.clusters.find((item) => item.id === selected) ?? null;
  const neighbours = cluster
    ? shownLinks
        .filter((link) => link.source === cluster.id || link.target === cluster.id)
        .map((link) => ({ other: model.clusters.find((item) => item.id === (link.source === cluster.id ? link.target : link.source)), count: link.count }))
        .slice(0, 8)
    : [];

  if (!overview) return <p className="ontology-dashboard-empty">Loading the graph&apos;s counts…</p>;
  if (!model.clusters.length) return <p className="ontology-dashboard-empty">No counted class in this graph yet: its counts are still being computed.</p>;

  return (
    <div className="graph-workspace-body" data-mode="clusters">
      <section className="graph-workspace-centre" aria-label="Clusters">
        <div className="graph-workspace-toolbar">
          {within ? (
            <button type="button" className="access-policy-back shrink-0" onClick={() => { setWithin(null); setSelected(within); }}>
              <ArrowLeft size={14} aria-hidden /> All categories
            </button>
          ) : (
            <Tabs
              label="Group by"
              variant="segmented"
              items={[
                { id: 'bucket', label: 'BFO category' },
                { id: 'class', label: 'Class' },
              ]}
              value={grouping}
              onChange={(next: ClusterGrouping) => {
                setGrouping(next);
                setSelected(null);
              }}
            />
          )}
          {within ? <strong className="text-sm">{bucketByType(within).label === within ? within : `${bucketByType(within).label} · ${within}`}</strong> : null}
          <label className="graph-workspace-weight" title="Hide the links between clusters lighter than this">
            Links ≥
            <input type="range" min={1} max={Math.max(1, maxLink)} value={Math.min(minWeight, Math.max(1, maxLink))} onChange={(event) => setMinWeight(Number(event.target.value))} />
            <span>{minWeight.toLocaleString()}</span>
          </label>
          <span className="graph-workspace-count" role="status">
            {model.clusters.length} {model.clusters.length === 1 ? 'cluster' : 'clusters'} · {shownLinks.length} {shownLinks.length === 1 ? 'link' : 'links'}
          </span>
        </div>
        {links == null ? (
          <p className="graph-workspace-notice" role="status">
            The relations between clusters are computed with this graph&apos;s next count refresh. The clusters and their sizes are already real.
          </p>
        ) : null}
        <div className="graph-workspace-canvas">
          <GraphFlowCanvas
            nodes={model.clusters.map((item) => ({
              id: item.id,
              label: item.label,
              detail: `${item.count.toLocaleString()} individuals`,
              color: item.color,
              border: item.border,
              size: Math.round(56 + Math.sqrt(item.count / heaviest) * 120),
            }))}
            edges={shownLinks.map((link) => ({
              id: `${link.source}|${link.target}`,
              source: link.source,
              target: link.target,
              label: link.count.toLocaleString(),
              width: 1 + (Math.log10(1 + link.count) / Math.log10(1 + maxLink)) * 6,
              directed: false,
            }))}
            positions={positions}
            selectedId={selected}
            showEdgeLabels={shownLinks.length <= 60}
            fitKey={`${grouping}:${within ?? ''}:${model.clusters.length}`}
            onSelect={setSelected}
            onOpen={(id) => {
              if (!within && grouping === 'bucket') {
                setWithin(id);
                setSelected(null);
              } else onExploreClass(id);
            }}
            ariaLabel="Clusters canvas"
          />
        </div>
        <p className="graph-workspace-legend-note">
          Positions come from a force layout over the links between clusters: closeness says they are linked, not that they mean the same. Double click a category to
          open its classes, a class to explore its individuals.
        </p>
      </section>
      {cluster ? (
        <aside className="graph-workspace-panel graph-workspace-right" aria-label="Selected cluster">
          <div className="graph-workspace-panel-head">
            <strong className="truncate">{cluster.label}</strong>
          </div>
          <dl className="graph-cluster-figures">
            <div>
              <dt>Individuals</dt>
              <dd>{cluster.count.toLocaleString()}</dd>
            </div>
            <div>
              <dt>Internal relations</dt>
              <dd>{links == null ? '—' : cluster.internal.toLocaleString()}</dd>
            </div>
            <div>
              <dt>External relations</dt>
              <dd>{links == null ? '—' : cluster.external.toLocaleString()}</dd>
            </div>
          </dl>
          <div className="graph-workspace-actions">
            {!within && grouping === 'bucket' ? (
              <button type="button" className="ontology-quick-filter" onClick={() => { setWithin(cluster.id); setSelected(null); }}>
                Drill down
              </button>
            ) : (
              <button type="button" className="ontology-quick-filter" onClick={() => onExploreClass(cluster.id)}>
                Open in Explore
              </button>
            )}
          </div>
          {neighbours.length ? (
            <section className="graph-workspace-section">
              <h4>Most linked to</h4>
              {neighbours.map(({ other, count }) =>
                other ? (
                  <button key={other.id} type="button" className="graph-neighbour-group" onClick={() => setSelected(other.id)}>
                    <span>{other.label}</span>
                    <span className="graph-check-count">{count.toLocaleString()}</span>
                  </button>
                ) : null,
              )}
            </section>
          ) : null}
          <section className="graph-workspace-section">
            <h4>
              Composition <small>{cluster.classes.length} {cluster.classes.length === 1 ? 'class' : 'classes'}</small>
            </h4>
            {cluster.classes.slice(0, 25).map((item) => (
              <div key={item.uri} className="graph-neighbour-group">
                <span title={item.uri}>{item.label}</span>
                <span className="graph-check-count">{item.count.toLocaleString()}</span>
                <button type="button" className="graph-link-row" onClick={() => onExploreClass(item.uri)}>
                  Explore
                </button>
              </div>
            ))}
            {cluster.classes.length > 25 ? <p className="graph-browser-muted">And {cluster.classes.length - 25} more classes.</p> : null}
          </section>
        </aside>
      ) : null}
    </div>
  );
}

/** A mode whose data the graph cannot give yet: what it will show and what it waits for. */
export function GraphModePending({ title, issue, needs, shows }: { title: string; issue: number; needs: string[]; shows: string[] }) {
  return (
    <div className="graph-mode-pending">
      <Notice tone="info">
        <strong>{title} is not available yet.</strong> It is planned in #{issue}; nothing here is simulated.
      </Notice>
      <div className="graph-mode-pending-grid">
        <section>
          <h4>It will show</h4>
          <ul>
            {shows.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
        <section>
          <h4>It waits for</h4>
          <ul>
            {needs.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  );
}
