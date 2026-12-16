'use client';

/**
 * Network › Clusters (#2026): the graph's structure without its individuals. Its classes
 * grouped by BFO category (or one cluster per class, within a category after a drill-down),
 * sized by their individuals, with the relations between groups summed from the read model's
 * class links. Every cluster is a real group: nothing is computed by a community algorithm.
 * "Instances" shows individuals instead: the graph's first ones with their neighbours and
 * relations (Explore's seed), coloured by BFO category.
 */
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { ArrowLeft, ArrowUpRight, Search, SlidersHorizontal, X } from 'lucide-react';
import { ToolbarButton } from '@/components/database-view/primitives';
import { Notice } from '@/components/ui/notice';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import { readGraph } from '@/hooks/use-graph-request';
import { explorerRequest, type ExplorerOverview, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import {
  EXPLORE_BUDGET,
  bucketByType,
  clusterGraph,
  forceLayout,
  type ClusterGrouping,
  type ReadIndividual,
  toggleIn,
  type ReadRelation,
  classShown,
  toggleClassFilter,
} from '@/lib/graph-exploration';
import { FacetHead } from './graph-facet-head';
import { GraphFlowCanvas } from './graph-flow-canvas';
import { NETWORK_SEARCH_INPUT, type NetworkBarSlots } from './graph-network-bar';

type Grouping = ClusterGrouping | 'instances';
/** Classes listed in the filters before "Show all". */
const CLASSES_SHOWN = 12;
const GROUPINGS: Array<{ id: Grouping; label: string }> = [
  { id: 'class', label: 'Classes' },
  { id: 'instances', label: 'Instances' },
  { id: 'bucket', label: 'BFO 7B' },
];
type InstancePage = { items: ReadIndividual[]; neighbors?: ReadIndividual[]; relations?: ReadRelation[]; relations_truncated?: boolean };

/** The individuals and relations of a network page, once each, as canvas discs and lines. */
export function instanceNetwork(page: InstancePage, bucketOf: (classUri: string) => BfoBucketDef, search = '', hidden: (classUri: string) => boolean = () => false) {
  const individuals = new Map<string, ReadIndividual>();
  for (const item of [...page.items, ...(page.neighbors ?? [])]) if (!individuals.has(item.uri)) individuals.set(item.uri, item);
  const needle = search.trim().toLowerCase();
  const kept = new Set(
    [...individuals.values()]
      .filter((item) => !hidden(item.class_uri ?? '') && (!needle || (item.label || item.uri).toLowerCase().includes(needle)))
      .map((item) => item.uri),
  );
  const seen = new Set<string>();
  const relations: ReadRelation[] = [];
  const degree = new Map<string, number>();
  for (const relation of page.relations ?? []) {
    const key = `${relation.source}|${relation.predicate}|${relation.target}`;
    if (seen.has(key) || relation.source === relation.target || !kept.has(relation.source) || !kept.has(relation.target)) continue;
    seen.add(key);
    relations.push(relation);
    for (const end of [relation.source, relation.target]) degree.set(end, (degree.get(end) ?? 0) + 1);
  }
  const nodes = [...kept].map((uri) => {
    const item = individuals.get(uri)!;
    const bucket = bucketOf(item.class_uri ?? '');
    return {
      id: uri,
      label: item.label || uri.split(/[#/]/).pop() || uri,
      detail: item.class_label || '',
      image: item.image,
      color: bucket.color,
      border: bucket.border,
      size: 44 + Math.min(degree.get(uri) ?? 0, 12) * 4,
      classUri: item.class_uri ?? '',
    };
  });
  return { nodes, relations, degree };
}

export function GraphClustersMode({
  bar,
  target,
  graphUri,
  overview,
  labels,
  bucketOf,
  onExploreClass,
  onExploreBucket,
  onExploreIndividual,
  onOpenIndividual,
  initialWithin = null,
}: {
  bar: (slots?: NetworkBarSlots) => ReactNode;
  target: KnowledgeGraphTarget;
  graphUri: string;
  /** Opens Explore on one individual. */
  onExploreIndividual: (uri: string) => void;
  onOpenIndividual?: (uri: string) => void;
  overview: ExplorerOverview | null;
  /** A BFO category to open on (from the Overview's composition). */
  initialWithin?: string | null;
  labels: Map<string, string>;
  bucketOf: (classUri: string) => BfoBucketDef;
  onExploreClass: (classUri: string) => void;
  /** Explore the individuals of one BFO category. */
  onExploreBucket: (bucketType: string) => void;
}) {
  const [grouping, setGrouping] = useState<Grouping>('class');
  const [within, setWithin] = useState<string | null>(initialWithin);
  const [selected, setSelected] = useState<string | null>(null);
  const [minWeight, setMinWeight] = useState(1);
  const [search, setSearch] = useState('');
  const [left, setLeft] = useState(true);
  const [hiddenBuckets, setHiddenBuckets] = useState<string[]>([]);
  const [hiddenClasses, setHiddenClasses] = useState<string[]>([]);
  const [allClasses, setAllClasses] = useState(false);
  const counted = useMemo(() => (overview?.classes ?? []).filter((item) => item.count > 0), [overview]);
  const isHidden = useCallback(
    (classUri: string) => hiddenBuckets.includes(bucketOf(classUri).type) || hiddenClasses.includes(classUri),
    [hiddenBuckets, hiddenClasses, bucketOf],
  );
  // The filters' choices: the BFO categories and the classes of the graph, by individuals.
  const facets = useMemo(() => {
    const buckets = new Map<string, { bucket: BfoBucketDef; count: number }>();
    for (const item of counted) {
      const bucket = bucketOf(item.uri);
      const entry = buckets.get(bucket.type) ?? { bucket, count: 0 };
      entry.count += item.count;
      buckets.set(bucket.type, entry);
    }
    return {
      buckets: [...buckets.values()].sort((a, b) => b.count - a.count),
      // Every class: those of a category left out stay listed, unticked.
      classes: counted
        .map((item) => ({
          uri: item.uri,
          label: labels.get(item.uri) || item.label || item.uri.split(/[#/]/).pop() || item.uri,
          count: item.count,
          color: bucketOf(item.uri).color,
          bucket: bucketOf(item.uri).type,
        }))
        .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label)),
    };
  }, [counted, bucketOf, labels]);
  const classes = useMemo(() => counted.filter((item) => !isHidden(item.uri)), [counted, isHidden]);
  const links = overview?.class_links;
  const grouped = useMemo(() => clusterGraph(classes, links, bucketOf, labels, within || grouping === 'instances' ? 'class' : grouping, within), [classes, links, bucketOf, labels, grouping, within]);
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

  // Instances: Explore's graph seed, read once when the grouping is first asked for.
  const showInstances = grouping === 'instances' && !within;
  const [instancePage, setInstancePage] = useState<{ page: InstancePage | null; error: string | null }>({ page: null, error: null });
  useEffect(() => {
    if (!showInstances || instancePage.page) return;
    const controller = new AbortController();
    const request = explorerRequest(target, 'network', { graph_uris: [graphUri], class_uris: [], search: '', offset: 0, limit: EXPLORE_BUDGET.seed });
    readGraph<InstancePage>(request.endpoint, JSON.stringify(request.body), controller.signal)
      .then((page) => setInstancePage({ page, error: null }))
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setInstancePage({ page: null, error: reason instanceof Error ? reason.message : 'Could not load the individuals.' });
      });
    return () => controller.abort();
  }, [showInstances, instancePage.page, target, graphUri]);
  const instanceModel = useMemo(() => (instancePage.page ? instanceNetwork(instancePage.page, bucketOf, search, isHidden) : null), [instancePage.page, bucketOf, search, isHidden]);
  const instancePositions = useMemo(
    () =>
      instanceModel
        ? forceLayout(instanceModel.nodes.map((node) => node.id), instanceModel.relations.map((relation) => ({ source: relation.source, target: relation.target, weight: 1 })), { spacing: 110 })
        : {},
    [instanceModel],
  );
  const instance = showInstances && instanceModel ? instanceModel.nodes.find((node) => node.id === selected) ?? null : null;

  const choices = within ? (
    <div className="ontology-hierarchy-gap-quick graph-workspace-layouts">
      <button type="button" className="ontology-quick-filter inline-flex items-center gap-1" onClick={() => { setWithin(null); setSelected(within); }}>
        <ArrowLeft size={12} aria-hidden /> All buckets
      </button>
      <span className="text-xs font-medium">{bfoBucketName(bucketByType(within))}</span>
    </div>
  ) : (
    <div className="ontology-hierarchy-gap-quick graph-workspace-layouts" role="group" aria-label="Group by">
      {GROUPINGS.map(({ id, label }) => (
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
          {label}
        </button>
      ))}
    </div>
  );
  const slots: NetworkBarSlots = {
    count: showInstances
      ? instanceModel
        ? `${instanceModel.nodes.length} individuals · ${instanceModel.relations.length} relations`
        : ''
      : `${model.clusters.length} ${model.clusters.length === 1 ? 'cluster' : 'clusters'} · ${shownLinks.length} ${shownLinks.length === 1 ? 'link' : 'links'}`,
    search: (
      <div className="relative">
        <Search size={13} className="absolute left-2 top-1/2 -translate-y-1/2 text-muted-foreground" aria-hidden />
        <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search" aria-label={showInstances ? 'Search the individuals' : 'Search the clusters'} className={NETWORK_SEARCH_INPUT} />
      </div>
    ),
    tools: (
      <ToolbarButton active={left} title="Filters" aria-label="Filters" aria-pressed={left} onClick={() => setLeft((open) => !open)}>
        <SlidersHorizontal size={13} aria-hidden />
      </ToolbarButton>
    ),
  };
  // As Explore's: the filters in a panel on the left, open from the start, the layout at its bottom.
  const filters = left ? (
    <aside className="graph-workspace-panel graph-workspace-left" aria-label="Cluster filters">
      <div className="graph-workspace-panel-head">
        <strong>Filters</strong>
        <button type="button" className="graph-icon-button" aria-label="Close the filters" onClick={() => setLeft(false)}>
          <X size={14} aria-hidden />
        </button>
      </div>
      <section className="graph-workspace-section">
        <FacetHead
          title="BFO categories"
          all={!hiddenBuckets.length}
          none={facets.buckets.every(({ bucket }) => hiddenBuckets.includes(bucket.type))}
          onAll={() => setHiddenBuckets([])}
          onNone={() => setHiddenBuckets(facets.buckets.map(({ bucket }) => bucket.type))}
        />
        {facets.buckets.map(({ bucket, count }) => (
          <label key={bucket.type} className="graph-check">
            <input type="checkbox" checked={!hiddenBuckets.includes(bucket.type)} onChange={() => setHiddenBuckets((current) => toggleIn(current, bucket.type))} />
            <span className="graph-check-swatch" style={{ background: bucket.color }} />
            <span className="graph-check-label">{bfoBucketName(bucket)}</span>
            <span className="graph-check-count">{count.toLocaleString()}</span>
          </label>
        ))}
      </section>
      <section className="graph-workspace-section">
        <FacetHead
          title="Classes"
          all={facets.classes.every((item) => classShown({ hiddenBuckets, hiddenClasses }, item))}
          none={!!facets.classes.length && facets.classes.every((item) => !classShown({ hiddenBuckets, hiddenClasses }, item))}
          onAll={() => { setHiddenClasses([]); setHiddenBuckets([]); }}
          onNone={() => setHiddenClasses(facets.classes.map((item) => item.uri))}
        />
        {(allClasses ? facets.classes : facets.classes.slice(0, CLASSES_SHOWN)).map((item) => (
          <label key={item.uri} className="graph-check" title={item.uri}>
            <input
              type="checkbox"
              checked={classShown({ hiddenBuckets, hiddenClasses }, item)}
              onChange={() => {
                const next = toggleClassFilter(
                  { hiddenBuckets, hiddenClasses },
                  item,
                  facets.classes.filter((other) => other.bucket === item.bucket).map((other) => other.uri),
                );
                setHiddenBuckets(next.hiddenBuckets);
                setHiddenClasses(next.hiddenClasses);
              }}
            />
            <span className="graph-check-swatch" style={{ background: item.color }} />
            <span className="graph-check-label">{item.label}</span>
            <span className="graph-check-count">{item.count.toLocaleString()}</span>
          </label>
        ))}
        {facets.classes.length > CLASSES_SHOWN ? (
          <button type="button" className="graph-link-row" onClick={() => setAllClasses((open) => !open)}>
            {allClasses ? 'Show fewer' : `Show all ${facets.classes.length}`}
          </button>
        ) : null}
        {hiddenBuckets.length || hiddenClasses.length ? (
          <button type="button" className="graph-link-row graph-clear-picked" onClick={() => { setHiddenBuckets([]); setHiddenClasses([]); }}>
            Show every category and class
          </button>
        ) : null}
      </section>
      {showInstances ? (
        <section className="graph-workspace-section">
          <h4>Individuals</h4>
          <p className="graph-workspace-hint">
            The graph&apos;s first {EXPLORE_BUDGET.seed} individuals with their neighbours and relations (200 at most), coloured by BFO category. Select one to see its links; open it in
            Explore to follow them further.
          </p>
        </section>
      ) : (
      <section className="graph-workspace-section">
        <h4>Relations between groups</h4>
        <p className="graph-workspace-hint">A line joins two groups when their individuals are related; its number is how many relations. At 1 every line shows; raise it to hide the lines with fewer relations.</p>
        <label className="graph-workspace-weight" title="Hide the lines between groups with fewer relations than this">
          At least
          <input type="range" min={1} max={Math.max(1, maxLink)} value={Math.min(minWeight, Math.max(1, maxLink))} onChange={(event) => setMinWeight(Number(event.target.value))} />
          <span>{minWeight.toLocaleString()}</span>
        </label>
      </section>
      )}
      <section className="graph-workspace-section graph-workspace-layout-section">
        <h4>Layout</h4>
        {choices}
      </section>
    </aside>
  ) : null;

  if (showInstances)
    return (
      <>
        {bar(slots)}
        <div className="graph-workspace-body" data-mode="clusters">
          {filters}
          <section className="graph-workspace-centre" aria-label="Instances">
            {instancePage.page?.relations_truncated ? (
              <p className="graph-workspace-notice" role="status">Some relations were left out (200 at most): open an individual in Explore to page through its own.</p>
            ) : null}
            <div className="graph-workspace-canvas">
              {instanceModel ? (
                <GraphFlowCanvas
                  nodes={instanceModel.nodes}
                  edges={instanceModel.relations.map((relation) => ({
                    id: `${relation.source}|${relation.predicate}|${relation.target}`,
                    source: relation.source,
                    target: relation.target,
                    label: relation.label || relation.predicate.split(/[#/]/).pop() || relation.predicate,
                  }))}
                  positions={instancePositions}
                  selectedId={selected}
                  showEdgeLabels={false}
                  frameSelection
                  fitKey={`instances:${instanceModel.nodes.length}`}
                  onSelect={setSelected}
                  onOpen={onExploreIndividual}
                  ariaLabel="Individuals canvas"
                />
              ) : instancePage.error ? (
                <p className="ontology-dashboard-empty" role="alert">{instancePage.error}</p>
              ) : (
                <p className="ontology-dashboard-empty" role="status">Loading the individuals…</p>
              )}
            </div>
            <p className="graph-workspace-legend-note">Double click an individual to explore it.</p>
          </section>
          {instance ? (
            <aside className="graph-workspace-panel graph-workspace-right" aria-label="Selected individual">
              <div className="graph-workspace-panel-head">
                <strong className="truncate" title={instance.label}>{instance.label}</strong>
                {onOpenIndividual ? (
                  <button type="button" className="graph-icon-button" aria-label={`Open the page of ${instance.label}`} title="Open its page" onClick={() => onOpenIndividual(instance.id)}>
                    <ArrowUpRight size={14} aria-hidden />
                  </button>
                ) : null}
                <span className="flex-1" />
                <button type="button" className="graph-icon-button" aria-label="Close" onClick={() => setSelected(null)}>
                  <X size={14} aria-hidden />
                </button>
              </div>
              <p className="graph-inspector-meta">{[instance.detail, bfoBucketName(bucketOf(instance.classUri))].filter(Boolean).join(' · ')}</p>
              <p className="graph-inspector-uri">{instance.id}</p>
              <dl className="graph-cluster-figures">
                <div>
                  <dt>Relations shown</dt>
                  <dd>{(instanceModel?.degree.get(instance.id) ?? 0).toLocaleString()}</dd>
                </div>
              </dl>
              <div className="graph-workspace-actions">
                <button type="button" className="ontology-quick-filter" onClick={() => onExploreIndividual(instance.id)}>
                  Open in Explore
                </button>
              </div>
            </aside>
          ) : null}
        </div>
      </>
    );
  if (!overview)
    return (
      <>
        {bar()}
        <p className="ontology-dashboard-empty">Loading the graph&apos;s counts…</p>
      </>
    );
  if (!counted.length)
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
              <>
                <button type="button" className="ontology-quick-filter" onClick={() => { setWithin(cluster.id); setSelected(null); }}>
                  Drill down
                </button>
                <button type="button" className="ontology-quick-filter" onClick={() => onExploreBucket(cluster.id)}>
                  Open in Explore
                </button>
              </>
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
