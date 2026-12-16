'use client';

/**
 * A graph's Network tab as an exploration workspace (#2023): four modes inside the tab
 * (Explore, Clusters, Paths, Timeline) over one exploration state. The state is kept per
 * graph in the browser tab, so a change of mode, an individual's page and the way back find
 * the canvas as it was left.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { BfoBucketDef } from '@/lib/bfo-buckets';
import { explorerQuery, type ExplorerOverview, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { SHOWN_EXPLORATION_MODES, loadExploration, saveExploration, type ExplorationMode, type ExplorationState } from '@/lib/graph-exploration';
import { GraphClustersMode, GraphModePending } from './graph-clusters-mode';
import { GraphExploreMode, exploreSeed } from './graph-explore-mode';
import { NetworkBar, type BarTab, type NetworkBarSlots } from './graph-network-bar';

/** When Paths and Timeline are planned. */
const PLANNED = 'January 2027';

export function networkMode(query: string): ExplorationMode {
  const mode = new URLSearchParams(query).get('mode');
  return SHOWN_EXPLORATION_MODES.some((item) => item.id === mode) ? (mode as ExplorationMode) : 'explore';
}

export function GraphNetworkWorkspace({
  target,
  graphUri,
  graphLabel,
  bucketOf,
  overview,
  labels,
  query,
  onNavigate,
  onOpenIndividual,
  extraTabs,
}: {
  /** Tabs after the modes (the Individuals tab's database views). */
  extraTabs?: BarTab[];
  target: KnowledgeGraphTarget;
  graphUri: string;
  graphLabel: string;
  bucketOf: (classUri: string) => BfoBucketDef;
  overview: ExplorerOverview | null;
  /** Class IRI -> label (the catalog's). */
  labels: Map<string, string>;
  query: string;
  onNavigate: (query: string) => void;
  onOpenIndividual?: (uri: string) => void;
}) {
  const key = `${target.scope === 'workspace' ? target.workspaceId : 'platform'}|${graphUri}`;
  const [state, setState] = useState<ExplorationState>(() => loadExploration(key, graphUri));
  useEffect(() => saveExploration(key, state), [key, state]);
  const mode = networkMode(query);
  const seed = exploreSeed(query);
  const setMode = (next: ExplorationMode) => onNavigate(explorerQuery(query, { mode: next === 'explore' ? null : next }));
  const bar = (slots: NetworkBarSlots = {}) => <NetworkBar mode={mode} onMode={setMode} extraTabs={extraTabs} {...slots} />;
  const exploreClass = useCallback(
    (classUri: string) => onNavigate(explorerQuery(query, { mode: null, seedClass: classUri, seedBucket: null, focus: null })),
    [onNavigate, query],
  );
  const exploreBucket = (bucketType: string) => onNavigate(explorerQuery(query, { mode: null, seedClass: null, seedBucket: bucketType, focus: null }));
  // The graph's BFO categories, by individuals: Explore lists those not drawn, unticked.
  const graphBuckets = useMemo(() => {
    const found = new Map<string, { bucket: BfoBucketDef; count: number }>();
    for (const item of overview?.classes ?? []) {
      if (item.count <= 0) continue;
      const bucket = bucketOf(item.uri);
      const entry = found.get(bucket.type) ?? { bucket, count: 0 };
      entry.count += item.count;
      found.set(bucket.type, entry);
    }
    return [...found.values()].sort((a, b) => b.count - a.count);
  }, [overview, bucketOf]);
  const bucketClasses = useCallback(
    (bucketType: string) => (overview?.classes ?? []).filter((item) => item.count > 0 && bucketOf(item.uri).type === bucketType).map((item) => item.uri),
    [overview, bucketOf],
  );

  let body;
  if (mode === 'clusters') body = (
      <GraphClustersMode
        bar={bar}
        target={target}
        graphUri={graphUri}
        overview={overview}
        labels={labels}
        bucketOf={bucketOf}
        onExploreClass={exploreClass}
        onExploreBucket={exploreBucket}
        onExploreIndividual={(uri) => onNavigate(explorerQuery(query, { mode: null, seedClass: null, seedBucket: null, focus: uri }))}
        onOpenIndividual={onOpenIndividual}
        initialWithin={new URLSearchParams(query).get('within')}
      />
    );
  else if (mode === 'paths')
    body = (
      <GraphModePending
        bar={bar()}
        title="Paths"
        issue={2027}
        planned={PLANNED}
        shows={[
          'The chains of asserted relations between a source and a target instance, as a graph and as a list',
          'Their intermediate instances, predicates, hops and the graph each triple comes from',
          'Depth (3 by default), direction, predicates allowed or excluded, generic hubs left out',
        ]}
        needs={[
          'A bounded path search on the server (depth, neighbour cap per step, timeout, at most 10 paths), limited to the graphs you may read',
          'Today the server reads one instance\'s neighbours at a time (Explore): a path search built on it in the browser would be unbounded',
        ]}
      />
    );
  else if (mode === 'timeline')
    body = (
      <GraphModePending
        bar={bar()}
        title="Timeline"
        issue={2028}
        planned={PLANNED}
        shows={[
          'A process timeline: roles, mandates, projects, processes and events as rows and intervals',
          'A temporal network: the relations active at a date or over a period',
          'Relations with no known date in a group of their own, never read as active or inactive',
        ]}
        needs={[
          'An inventory of the temporal properties the ontologies and this graph carry (event dates, process start and end, validity of relations)',
          'Keeping event dates apart from import and assertion dates, which the graph does not record yet',
        ]}
      />
    );
  else
    body = (
      <GraphExploreMode
        bar={bar}
        target={target}
        graphUri={graphUri}
        graphLabel={graphLabel}
        bucketOf={bucketOf}
        state={state}
        setState={setState}
        seed={seed}
        bucketClasses={bucketClasses}
        graphBuckets={graphBuckets}
        onOpenIndividual={onOpenIndividual}
      />
    );

  return (
    <div className="graph-network-workspace" data-mode={mode}>
      {body}
    </div>
  );
}
