'use client';

/**
 * Network › Clusters (#2026): the graph's structure without its individuals. Its classes
 * grouped by BFO category (or one cluster per class, within a category after a drill-down),
 * sized by their individuals, with the relations between groups summed from the read model's
 * class links. Every cluster is a real group: nothing is computed by a community algorithm.
 */
import { useMemo, useState, type ReactNode } from 'react';
import { ArrowLeft, Search, SlidersHorizontal, X } from 'lucide-react';
import { ToolbarButton } from '@/components/database-view/primitives';
import { Notice } from '@/components/ui/notice';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import type { ExplorerOverview } from '@/lib/graph-explorer';
import { bucketByType, clusterGraph, forceLayout, type ClusterGrouping } from '@/lib/graph-exploration';
import { GraphFlowCanvas } from './graph-flow-canvas';
import { NETWORK_SEARCH_INPUT, type NetworkBarSlots } from './graph-network-bar';

export function GraphClustersMode({
  bar,
  overview,
  labels,
  bucketOf,
  onExploreClass,
  initialWithin = null,
}: {
  bar: (slots?: NetworkBarSlots) => ReactNode;
  overview: ExplorerOverview | null;
  /** A BFO category to open on (from the Overview's composition). */
  initialWithin?: string | null;
  labels: Map<string, string>;
  bucketOf: (classUri: string) => BfoBucketDef;
  onExploreClass: (classUri: string) => void;
}) {
  const [grouping, setGrouping] = useState<ClusterGrouping>('class');
  const [within, setWithin] = useState<string | null>(initialWithin);
  const [selected, setSelected] = useState<string | null>(null);
  const [minWeight, setMinWeight] = useState(1);
  const [search, setSearch] = useState('');
  const [left, setLeft] = useState(true);
  const classes = useMemo(() => overview?.classes ?? [], [overview]);
  const links = overview?.class_links;
  const grouped = useMemo(() => clusterGraph(classes, links, bucketOf, labels, within ? 'class' : grouping, within), [classes, links, bucketOf, labels, grouping, within]);
  // The search keeps the clusters whose name, or one of whose classes, holds it.
  const model = useMemo(() => {
    const needle = search.trim().toLowerCase();
    if (!needle) return grouped;
    const kept = grouped.clusters.filter((item) => item.label.toLowerCase().includes(needle) || item.classes.some((c) => c.label.toLowerCase().includes(needle)));
    const ids = new Set(kept.map((item) => item.id));
    return { ...grouped, clusters: kept, links: grouped.links.filter((link) => ids.has(link.source) && ids.has(link.target)) };
  }, [grouped, search]);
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

  const choices = within ? (
    <div className="ontology-hierarchy-gap-quick graph-workspace-layouts">
      <button type="button" className="ontology-quick-filter inline-flex items-center gap-1" onClick={() => { setWithin(null); setSelected(within); }}>
        <ArrowLeft size={12} aria-hidden /> All buckets
      </button>
      <span className="text-xs font-medium">{bfoBucketName(bucketByType(within))}</span>
    </div>
  ) : (
    <div className="ontology-hierarchy-gap-quick graph-workspace-layouts" role="group" aria-label="Group by">
      {(['class', 'bucket'] as const).map((id) => (
        <button
          key={id}
          type="button"
          className="ontology-quick-filter"
          aria-pressed={grouping === id}
          onClick={() => {
            setGrouping(id);
            setSelected(null);
          }}
        >
          {id === 'bucket' ? 'BFO buckets' : 'Classes'}
        </button>
      ))}
    </div>
  );
  const slots: NetworkBarSlots = {
    count: `${model.clusters.length} ${model.clusters.length === 1 ? 'cluster' : 'clusters'} · ${shownLinks.length} ${shownLinks.length === 1 ? 'link' : 'links'}`,
    search: (
      <div className="relative">
        <Search size={13} className="absolute left-2 top-1/2 -translate-y-1/2 text-muted-foreground" aria-hidden />
        <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search" aria-label="Search the clusters" className={NETWORK_SEARCH_INPUT} />
      </div>
    ),
    tools: (
      <ToolbarButton active={left} title="Filters" aria-label="Filters" aria-pressed={left} onClick={() => setLeft((open) => !open)}>
        <SlidersHorizontal size={13} aria-hidden />
      </ToolbarButton>
    ),
  };
  // As Explore's: the layout and the links' threshold in a panel on the left, open from the start.
  const filters = left ? (
    <aside className="graph-workspace-panel graph-workspace-left" aria-label="Cluster filters">
      <div className="graph-workspace-panel-head">
        <strong>Filters</strong>
        <button type="button" className="graph-icon-button" aria-label="Close the filters" onClick={() => setLeft(false)}>
          <X size={14} aria-hidden />
        </button>
      </div>
      <section className="graph-workspace-section">
        <h4>Layout</h4>
        {choices}
      </section>
      <section className="graph-workspace-section">
        <h4>Relations between groups</h4>
        <p className="graph-workspace-hint">A line joins two groups when their individuals are related; its weight is the number of relations. Hide the lighter lines to read the main ones.</p>
        <label className="graph-workspace-weight" title="Hide the lines between groups with fewer relations than this">
          At least
          <input type="range" min={1} max={Math.max(1, maxLink)} value={Math.min(minWeight, Math.max(1, maxLink))} onChange={(event) => setMinWeight(Number(event.target.value))} />
          <span>{minWeight.toLocaleString()}</span>
        </label>
      </section>
    </aside>
  ) : null;

  if (!overview)
    return (
      <>
        {bar()}
        <p className="ontology-dashboard-empty">Loading the graph&apos;s counts…</p>
      </>
    );
  if (!grouped.clusters.length)
    return (
      <>
        {bar()}
        <p className="ontology-dashboard-empty">No counted class in this graph yet: its counts are still being computed.</p>
      </>
    );

  return (
    <>
    {bar(slots)}
    <div className="graph-workspace-body" data-mode="clusters">
      {filters}
      <section className="graph-workspace-centre" aria-label="Clusters">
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
    </>
  );
}

/** A mode whose data the graph cannot give yet: what it will show and what it waits for. */
export function GraphModePending({ bar, title, issue, planned, needs, shows }: { bar?: ReactNode; title: string; issue: number; planned: string; needs: string[]; shows: string[] }) {
  return (
    <>
    {bar}
    <div className="graph-mode-pending">
      <Notice tone="info">
        <strong>{title} is planned for {planned}</strong> (#{issue}); nothing here is simulated.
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
    </>
  );
}
