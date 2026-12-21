'use client';

/**
 * Network › Explore (#2025): the subgraph a person builds from a seed (a page of the graph,
 * a class, an individual), one step at a time. An individual's neighbours come from the
 * bounded neighbours read: a small neighbourhood is added at once, a hub shows its
 * distribution by direction and predicate first, then pages of 100. Three layouts draw the
 * same subgraph: BFO zones (the ontology network's), force-directed and radial.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type Dispatch, type SetStateAction } from 'react';
import dynamic from 'next/dynamic';
import type { ReactNode } from 'react';
import { ArrowUpRight, ChevronRight, Crosshair, EyeOff, Maximize2, PanelRight, Pin, RotateCcw, Search, SlidersHorizontal, X } from 'lucide-react';
import { ToolbarButton } from '@/components/database-view/primitives';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { readGraph } from '@/hooks/use-graph-request';
import { useFormatter, useTranslations } from 'next-intl';
import { msg, UserError, useText, type Message, type Text } from '@/i18n/message';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import { explorerRequest, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import {
  EXPLORE_BUDGET,
  EXPLORE_LAYOUTS,
  addToExploration,
  collapseIndividual,
  explorationFacets,
  forceLayout,
  hideIndividual,
  separateBoxes,
  radialLayout,
  classShown,
  resetFilters,
  toggleClassFilter,
  seedExploration,
  seedFilters,
  toggleIn,
  togglePinned,
  visibleExploration,
  type ExplorationState,
  type ExploreLayout,
  type ReadIndividual,
  type ReadRelation,
} from '@/lib/graph-exploration';
import { InstanceInspector } from '../instance-inspector';
import { FacetHead } from './graph-facet-head';
import { GraphFlowCanvas, type CanvasEdge, type CanvasNode } from './graph-flow-canvas';
import { NETWORK_SEARCH_INPUT, type NetworkBarSlots } from './graph-network-bar';

const OntologyFileNetworkFlow = dynamic(
  () => import('@/components/ontology/ontology-file-network-flow').then((mod) => mod.OntologyFileNetworkFlow),
  { ssr: false, loading: () => <NetworkLoading /> },
);

function NetworkLoading() {
  const t = useTranslations('graph.exploreMode');
  return <Loading label={t('loadingNetwork')} />;
}

/** What a failed read shows: our own message, else what the API said, else `fallback`. */
function failure(reason: unknown, fallback: Message): Text {
  if (reason instanceof UserError) return reason.text;
  return reason instanceof Error && reason.message ? reason.message : fallback;
}

/** A card of the canvas (180 × 48) with a margin: what two cards must keep between their centres. */
const EXPLORE_CARD_BOX = { width: 200, height: 66 };
/** Classes listed in the filters before "Show all". */
const CLASSES_SHOWN = 12;

type NetworkPage = { items: ReadIndividual[]; neighbors?: ReadIndividual[]; relations?: ReadRelation[]; has_more?: boolean; relations_truncated?: boolean };
type NeighborGroup = { direction: 'out' | 'in'; predicate: string; label: string; count: number };
type NeighborPage = {
  distribution: NeighborGroup[];
  items: ReadIndividual[];
  relations: Array<ReadRelation & { direction: string }>;
  total: number;
  has_more: boolean;
};
/** What the panel knows of the selected individual's neighbours: its groups and what was loaded of each. */
type Neighbourhood = { uri: string; groups: NeighborGroup[]; total: number; loaded: Record<string, number>; loading: string | null; error: Text | null };

const groupKey = (group: Pick<NeighborGroup, 'direction' | 'predicate'>) => `${group.direction}|${group.predicate}`;

/** The seed a query asks for: an individual, a class, else a page of the graph. */
export function exploreSeed(query: string): string {
  const p = new URLSearchParams(query);
  const focus = p.getAll('focus').filter(Boolean);
  const seedClass = p.get('seedClass');
  const seedBucket = p.get('seedBucket');
  // Several individuals picked together (IRIs hold no space).
  if (focus.length > 1) return `individuals:${focus.join(' ')}`;
  if (focus.length) return `individual:${focus[0]}`;
  return seedClass ? `class:${seedClass}` : seedBucket ? `bucket:${seedBucket}` : 'graph';
}

export function GraphExploreMode({
  bar,
  target,
  graphUri,
  graphLabel,
  bucketOf,
  state,
  setState,
  seed,
  bucketClasses,
  graphBuckets = [],
  onOpenIndividual,
  filtersOpen = true,
  ctrlWheelZoom = false,
}: {
  /** Whether the filters show at first (an instance's page starts with them closed). */
  filtersOpen?: boolean;
  /** Ctrl + wheel zooms the canvas, the wheel alone scrolls the page (an instance's page). */
  ctrlWheelZoom?: boolean;
  /** The graph's BFO categories, by individuals: those not drawn are listed unticked. */
  graphBuckets?: { bucket: BfoBucketDef; count: number }[];
  /** The classes of the graph in a BFO category (a `bucket:` seed reads their individuals). */
  bucketClasses: (bucketType: string) => string[];
  bar: (slots?: NetworkBarSlots) => ReactNode;
  target: KnowledgeGraphTarget;
  graphUri: string;
  graphLabel: string;
  bucketOf: (classUri: string) => BfoBucketDef;
  state: ExplorationState;
  setState: Dispatch<SetStateAction<ExplorationState>>;
  /** The seed the page asks for (`exploreSeed`). */
  seed: string;
  onOpenIndividual?: (uri: string) => void;
}) {
  const t = useTranslations('graph.exploreMode');
  const tl = useTranslations('graph.exploration.layouts');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const workspaceId = target.scope === 'workspace' ? target.workspaceId : '';
  /** What is being read, named in the notice: the seed, an individual's neighbours, a category. */
  const [loading, setLoading] = useState<'seed' | 'neighbours' | 'category' | null>(null);
  const [error, setError] = useState<Text | null>(null);
  const [truncated, setTruncated] = useState(false);
  // The filters show from the start (closed from their panel or the bar); the inspector opens on a click on an individual.
  const [left, setLeft] = useState(filtersOpen);
  const [right, setRight] = useState(false);
  const [hood, setHood] = useState<Neighbourhood | null>(null);
  const [fitKey, setFitKey] = useState(0);
  const root = useRef<HTMLDivElement | null>(null);

  const read = useCallback(
    async <T,>(kind: 'network' | 'neighbors' | 'instances', body: Record<string, unknown>, signal: AbortSignal) => {
      const request = explorerRequest(target, kind, { graph_uris: [graphUri], ...body });
      return readGraph<T>(request.endpoint, JSON.stringify(request.body), signal);
    },
    [target, graphUri],
  );

  // Seed the canvas when the page asks for another seed, or when it is empty.
  const seeded = state.seed === seed && Object.keys(state.nodes).length > 0;
  useEffect(() => {
    if (seeded) return;
    const controller = new AbortController();
    setLoading('seed');
    setError(null);
    const [kind, ...rest] = seed.split(':');
    const uri = rest.join(':');
    const picked = kind === 'individuals' ? uri.split(' ').slice(0, 100) : [];
    const body =
      kind === 'individual'
        ? { class_uris: [], search: uri, offset: 0, limit: 5 }
        : kind === 'individuals'
          ? { class_uris: [], instance_uris: picked, search: '', offset: 0, limit: picked.length }
          : { class_uris: kind === 'class' ? [uri] : kind === 'bucket' ? bucketClasses(uri) : [], search: '', offset: 0, limit: EXPLORE_BUDGET.seed };
    read<NetworkPage>('network', body, controller.signal)
      .then((page) => {
        let items = page.items;
        let relations = page.relations ?? [];
        if (kind === 'individual') {
          // The search matches IRIs containing the one asked for: keep that individual and its links.
          items = items.filter((item) => item.uri === uri);
          relations = relations.filter((relation) => relation.source === uri || relation.target === uri);
        }
        setTruncated(!!page.relations_truncated);
        setState((current) => {
          let next = seedFilters(seedExploration(current, seed, items, relations, page.neighbors ?? []), seed);
          if (kind === 'individual') next = { ...next, selected: uri, focus: uri };
          if (kind === 'individual' && next.nodes[uri]) next.nodes[uri] = { ...next.nodes[uri], expanded: true };
          return next;
        });
        setFitKey((value) => value + 1);
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setError(failure(reason, msg('graph.exploreMode.errors.network')));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(null);
      });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- seeded once per seed
  }, [seed, seeded, graphUri]);

  const selected = state.selected ? state.nodes[state.selected] ?? null : null;
  const classFilters = { hiddenBuckets: state.hiddenBuckets, hiddenClasses: state.hiddenClasses ?? [] };
  const filtered = !!(state.hiddenBuckets.length || (state.hiddenClasses ?? []).length || state.hiddenPredicates.length || state.hidden.length);
  // What the exploration is about, kept in view: the individuals of the seed, then the one selected.
  // "Clear all" lets go of the seed's individuals until another seed comes; the canvas stays.
  const [clearedSeed, setClearedSeed] = useState<string | null>(null);
  const picked = useMemo(() => {
    const [kind, ...rest] = seed.split(':');
    const seeded = clearedSeed === seed ? [] : kind === 'individual' ? [rest.join(':')] : kind === 'individuals' ? rest.join(':').split(' ') : [];
    const ids = seeded.filter((id) => state.nodes[id]);
    return state.selected && !ids.includes(state.selected) ? [...ids, state.selected] : ids;
  }, [seed, clearedSeed, state.nodes, state.selected]);
  const clearPicked = () => {
    setClearedSeed(seed);
    setState((current) => ({ ...current, selected: null }));
    setRight(false);
  };

  /** The first neighbours of an individual: all of them when few, else its groups first. */
  const expand = useCallback(
    async (uri: string) => {
      const controller = new AbortController();
      setLoading('neighbours');
      setError(null);
      try {
        const page = await read<NeighborPage>('neighbors', { instance_uri: uri, direction: 'any', offset: 0, limit: EXPLORE_BUDGET.autoNeighbors }, controller.signal);
        const loaded: Record<string, number> = {};
        if (!page.has_more) {
          setState((current) => addToExploration(current, page.items, page.relations, { expanded: uri }));
          for (const group of page.distribution) loaded[groupKey(group)] = group.count;
        } else setState((current) => (current.nodes[uri] ? { ...current, nodes: { ...current.nodes, [uri]: { ...current.nodes[uri], expanded: true } } } : current));
        setHood({ uri, groups: page.distribution, total: page.total, loaded, loading: null, error: null });
        setRight(true);
      } catch (reason) {
        setError(failure(reason, msg('graph.exploreMode.errors.neighbours')));
      } finally {
        setLoading(null);
      }
    },
    [read, setState],
  );

  /** The next page (100) of one group of the selected individual's neighbours. */
  const loadGroup = useCallback(
    async (group: NeighborGroup) => {
      if (!hood) return;
      const key = groupKey(group);
      const offset = hood.loaded[key] ?? 0;
      setHood({ ...hood, loading: key, error: null });
      try {
        const page = await read<NeighborPage>(
          'neighbors',
          { instance_uri: hood.uri, direction: group.direction, predicate: group.predicate, offset, limit: EXPLORE_BUDGET.neighborPage },
          new AbortController().signal,
        );
        setState((current) => addToExploration(current, page.items, page.relations, { expanded: hood.uri }));
        setHood((current) => (current ? { ...current, loading: null, loaded: { ...current.loaded, [key]: offset + page.items.length } } : current));
      } catch (reason) {
        setHood((current) => (current ? { ...current, loading: null, error: failure(reason, msg('graph.exploreMode.errors.neighbours')) } : current));
      }
    },
    [hood, read, setState],
  );

  const visible = useMemo(() => visibleExploration(state, bucketOf), [state, bucketOf]);
  const facets = useMemo(() => explorationFacets(state, bucketOf), [state, bucketOf]);
  // Every category of the graph: those drawn, then those not drawn yet (unticked; ticking draws some).
  const bucketChoices = useMemo(() => {
    const drawn = facets.buckets.map((item) => ({ ...item, drawn: true, total: item.count }));
    const absent = graphBuckets
      .filter((item) => !facets.buckets.some((shown) => shown.bucket.type === item.bucket.type))
      .map((item) => ({ bucket: item.bucket, count: 0, drawn: false, total: item.count }));
    return [...drawn, ...absent];
  }, [facets.buckets, graphBuckets]);
  // Draw a page of a category's individuals that the canvas does not hold yet.
  const drawBucket = (bucketType: string) => {
    const classUris = bucketClasses(bucketType);
    if (!classUris.length) return;
    const controller = new AbortController();
    setLoading('category');
    read<NetworkPage>('network', { class_uris: classUris, search: '', offset: 0, limit: EXPLORE_BUDGET.seed }, controller.signal)
      .then((page) => {
        setState((current) => ({
          ...addToExploration(current, page.items, page.relations ?? []),
          hiddenBuckets: current.hiddenBuckets.filter((type) => type !== bucketType),
        }));
        setFitKey((value) => value + 1);
      })
      .catch((reason: unknown) => setError(failure(reason, msg('graph.exploreMode.errors.category'))))
      .finally(() => setLoading(null));
  };
  const [allClasses, setAllClasses] = useState(false);
  const ids = useMemo(() => visible.nodes.map((node) => node.id).sort(), [visible.nodes]);
  const links = visible.edges;
  const centre = state.focus || state.selected;
  const positions = useMemo(() => {
    if (state.layout === 'radial') return radialLayout(ids, links, centre);
    // Linked cards pull close, then any that overlap are moved apart.
    if (state.layout === 'force') return separateBoxes(forceLayout(ids, links, { spacing: 120 }), EXPLORE_CARD_BOX);
    return {};
    // eslint-disable-next-line react-hooks/exhaustive-deps -- laid out again when the drawn set changes
  }, [state.layout, ids.join('|'), links.map((link) => link.id).join('|'), state.layout === 'radial' ? centre : null]);

  const canvasNodes = useMemo<CanvasNode[]>(
    () =>
      visible.nodes.map((node) => {
        const bucket = bucketOf(node.classUri);
        return {
          id: node.id,
          label: node.label,
          detail: node.classLabel,
          image: node.image,
          color: bucket.color,
          border: bucket.border,
          pinned: state.pinned.includes(node.id),
          expanded: node.expanded,
        };
      }),
    [visible.nodes, bucketOf, state.pinned],
  );
  const canvasEdges = useMemo<CanvasEdge[]>(() => visible.edges.map((edge) => ({ id: edge.id, source: edge.source, target: edge.target, label: edge.label })), [visible.edges]);
  const showLabels = state.showPredicates && !visible.dense;

  const select = (id: string | null) => {
    setState((current) => ({ ...current, selected: id }));
    if (id && hood?.uri !== id) setHood(null);
    setRight(!!id);
  };

  const fullscreen = () => {
    const node = root.current;
    if (!node) return;
    if (document.fullscreenElement) void document.exitFullscreen();
    else void node.requestFullscreen?.();
  };

  let canvas;
  if (error && !visible.nodes.length) canvas = <Notice tone="error">{text(error)}</Notice>;
  else if (!seeded && loading) canvas = <Loading label={t(`loading.${loading}`)} />;
  else if (!visible.nodes.length)
    canvas = <p className="ontology-dashboard-empty">{Object.keys(state.nodes).length ? t('allHidden') : t('nothingToExplore')}</p>;
  else if (state.layout === 'zones')
    canvas = (
      <OntologyFileNetworkFlow
        key={`zones:${ids.length}:${links.length}`}
        nodes={visible.nodes.map((node) => ({
          id: node.id,
          label: node.label,
          type: bucketOf(node.classUri).type,
          properties: { iri: node.id, detail: node.classLabel, class_uri: node.classUri, class_label: node.classLabel },
        }))}
        edges={visible.edges.map((edge) => ({ id: edge.id, source: edge.source, target: edge.target, type: edge.predicate, label: showLabels ? edge.label : '' }))}
        zones={state.zones}
        selectedNodeId={state.selected}
        focusOnSelect={!!state.selected}
        onSelect={select}
      />
    );
  else
    canvas = (
      <GraphFlowCanvas
        nodes={canvasNodes}
        edges={canvasEdges}
        positions={positions}
        selectedId={state.selected}
        frameSelection
        focusId={state.layout === 'radial' ? centre : null}
        showEdgeLabels={showLabels}
        fitKey={`${state.layout}:${fitKey}:${state.layout === 'radial' ? centre : ''}:${state.hiddenBuckets.join(',')}:${(state.hiddenClasses ?? []).join(',')}`}
        onSelect={select}
        onOpen={(id) => void expand(id)}
        ariaLabel={t('canvasLabel')}
        ctrlWheelZoom={ctrlWheelZoom}
      />
    );

  const slots: NetworkBarSlots = {
    count: t('count', { instances: visible.nodes.length, relations: visible.edges.length }),
    search: (
      <IndividualSearch
        read={read}
        onPick={(item) => {
          setState((current) => ({ ...addToExploration(current, [item], []), selected: item.uri, focus: item.uri }));
          setRight(true);
          void expand(item.uri);
        }}
      />
    ),
    tools: (
      <>
        <ToolbarButton active={left} title={t('filters')} aria-label={t('filters')} aria-pressed={left} onClick={() => setLeft((open) => !open)}>
          <SlidersHorizontal size={13} aria-hidden />
        </ToolbarButton>
        <ToolbarButton
          active={!!selected && right}
          title={selected ? tc('inspector') : t('selectToInspect')}
          aria-label={tc('inspector')}
          aria-pressed={!!selected && right}
          disabled={!selected}
          className={selected ? undefined : 'cursor-not-allowed opacity-40'}
          onClick={() => setRight((open) => !open)}
        >
          <PanelRight size={13} aria-hidden />
        </ToolbarButton>
        <ToolbarButton title={t('resetTitle')} aria-label={t('resetLabel')} onClick={() => setState((current) => ({ ...current, seed: '' }))}>
          <RotateCcw size={13} aria-hidden />
        </ToolbarButton>
        <ToolbarButton title={t('fullScreen')} aria-label={t('fullScreen')} onClick={fullscreen}>
          <Maximize2 size={13} aria-hidden />
        </ToolbarButton>
      </>
    ),
  };

  return (
    <>
    {bar(slots)}
    <div ref={root} className="graph-workspace-body" data-mode="explore">
      {left ? (
        <aside className="graph-workspace-panel graph-workspace-left" aria-label={t('filtersPanel')}>
          <div className="graph-workspace-panel-head">
            <strong>{t('filters')}</strong>
            <button type="button" className="graph-icon-button" aria-label={t('closeFilters')} onClick={() => setLeft(false)}>
              <X size={14} aria-hidden />
            </button>
          </div>
          <div className="graph-facet-toggle graph-filters-reset">
            <button
              type="button"
              disabled={!filtered}
              onClick={() => setState(resetFilters)}
              title={t('resetFiltersTitle')}
            >
              {t('resetFilters')}
            </button>
          </div>
          <section className="graph-workspace-section" aria-label={tc('instances')}>
            <h4>{tc('instances')}</h4>
            {picked.length ? (
              picked.map((id) => {
                const node = state.nodes[id];
                return (
                  <button
                    key={id}
                    type="button"
                    className="graph-link-row graph-picked-row"
                    aria-current={state.selected === id ? 'true' : undefined}
                    title={id}
                    onClick={() => select(id)}
                  >
                    <span className="graph-check-swatch" style={{ background: bucketOf(node?.classUri ?? '').color }} />
                    <span className="graph-check-label">{node?.label || id.split(/[#/]/).filter(Boolean).pop() || id}</span>
                  </button>
                );
              })
            ) : (
              <p className="graph-browser-muted">{t('clickToSelect')}</p>
            )}
            {picked.length ? (
              <button type="button" className="graph-link-row graph-clear-picked" onClick={clearPicked}>
                {t('clearInstances')}
              </button>
            ) : null}
          </section>
          <section className="graph-workspace-section">
            <h4>{tc('scope')}</h4>
            <label className="graph-check">
              <input type="radio" checked readOnly /> {t('currentGraph')}
            </label>
            <label className="graph-check is-disabled" title={t('scopesLater')}>
              <input type="radio" disabled /> {t('connectedKnowledge')}
            </label>
            <label className="graph-check is-disabled" title={t('scopesLater')}>
              <input type="radio" disabled /> {tc('workspace')}
            </label>
          </section>
          <section className="graph-workspace-section">
            <FacetHead
              title={t('bfoCategories')}
              all={!state.hiddenBuckets.length}
              none={facets.buckets.every(({ bucket }) => state.hiddenBuckets.includes(bucket.type))}
              onAll={() => setState((current) => ({ ...current, hiddenBuckets: [] }))}
              onNone={() => setState((current) => ({ ...current, hiddenBuckets: facets.buckets.map(({ bucket }) => bucket.type) }))}
            />
            {bucketChoices.length ? (
              bucketChoices.map(({ bucket, count, drawn, total }) => (
                <label
                  key={bucket.type}
                  className={drawn ? 'graph-check' : 'graph-check is-absent'}
                  title={drawn ? undefined : t('absentBucket', { total })}
                >
                  <input
                    type="checkbox"
                    checked={drawn && !state.hiddenBuckets.includes(bucket.type)}
                    disabled={loading !== null}
                    onChange={() => (drawn ? setState((current) => ({ ...current, hiddenBuckets: toggleIn(current.hiddenBuckets, bucket.type) })) : drawBucket(bucket.type))}
                  />
                  <span className="graph-check-swatch" style={{ background: bucket.color }} />
                  <span className="graph-check-label">{bfoBucketName(bucket, text)}</span>
                  <span className="graph-check-count">{count}</span>
                </label>
              ))
            ) : (
              <p className="graph-browser-muted">{t('noneDrawn')}</p>
            )}
          </section>
          <section className="graph-workspace-section">
            <FacetHead
              title={tc('classes')}
              all={facets.classes.every((item) => classShown(classFilters, item))}
              none={!!facets.classes.length && facets.classes.every((item) => !classShown(classFilters, item))}
              onAll={() => setState((current) => ({ ...current, hiddenClasses: [], hiddenBuckets: [] }))}
              onNone={() => setState((current) => ({ ...current, hiddenClasses: facets.classes.map((item) => item.uri) }))}
            />
            {facets.classes.length ? (
              <>
                {(allClasses ? facets.classes : facets.classes.slice(0, CLASSES_SHOWN)).map((item) => (
                  <label key={item.uri} className="graph-check" title={item.uri}>
                    <input
                      type="checkbox"
                      checked={classShown(classFilters, item)}
                      onChange={() =>
                        setState((current) =>
                          toggleClassFilter(
                            { ...current, hiddenClasses: current.hiddenClasses ?? [] },
                            item,
                            facets.classes.filter((other) => other.bucket === item.bucket).map((other) => other.uri),
                          ),
                        )
                      }
                    />
                    <span className="graph-check-swatch" style={{ background: item.color }} />
                    <span className="graph-check-label">{item.label || t('noClass')}</span>
                    <span className="graph-check-count">{format.number(item.count)}</span>
                  </label>
                ))}
                {facets.classes.length > CLASSES_SHOWN ? (
                  <button type="button" className="graph-link-row" onClick={() => setAllClasses((open) => !open)}>
                    {allClasses ? t('showFewer') : t('showAll', { count: facets.classes.length })}
                  </button>
                ) : null}
              </>
            ) : (
              <p className="graph-browser-muted">{t('noneDrawn')}</p>
            )}
          </section>
          <section className="graph-workspace-section">
            <FacetHead
              title={t('relationships')}
              all={!state.hiddenPredicates.length}
              none={!!facets.predicates.length && facets.predicates.every((item) => state.hiddenPredicates.includes(item.predicate))}
              onAll={() => setState((current) => ({ ...current, hiddenPredicates: [] }))}
              onNone={() => setState((current) => ({ ...current, hiddenPredicates: facets.predicates.map((item) => item.predicate) }))}
            />
            {facets.predicates.length ? (
              facets.predicates.map((item) => (
                <label key={item.predicate} className="graph-check" title={item.predicate}>
                  <input
                    type="checkbox"
                    checked={!state.hiddenPredicates.includes(item.predicate)}
                    onChange={() => setState((current) => ({ ...current, hiddenPredicates: toggleIn(current.hiddenPredicates, item.predicate) }))}
                  />
                  <span className="graph-check-label">{item.label}</span>
                  <span className="graph-check-count">{item.count}</span>
                </label>
              ))
            ) : (
              <p className="graph-browser-muted">{t('noRelation')}</p>
            )}
          </section>
          <section className="graph-workspace-section">
            <h4>{t('display')}</h4>
            <label className="graph-check">
              <input type="checkbox" checked={state.showRelations} onChange={() => setState((current) => ({ ...current, showRelations: !current.showRelations }))} /> {t('relations')}
            </label>
            <label className="graph-check" title={visible.dense ? t('predicatesLeftOut', { count: EXPLORE_BUDGET.labelledEdges }) : undefined}>
              <input type="checkbox" checked={state.showPredicates} onChange={() => setState((current) => ({ ...current, showPredicates: !current.showPredicates }))} /> {t('predicateLabels')}
            </label>
            {state.layout === 'zones' ? (
              <label className="graph-check">
                <input type="checkbox" checked={state.zones} onChange={() => setState((current) => ({ ...current, zones: !current.zones }))} /> {t('zones')}
              </label>
            ) : null}
          </section>
          {state.pinned.length ? (
            <section className="graph-workspace-section">
              <h4>{t('pinned')}</h4>
              {state.pinned.map((id) => (
                <button key={id} type="button" className="graph-link-row" onClick={() => select(id)}>
                  {state.nodes[id]?.label ?? id}
                </button>
              ))}
            </section>
          ) : null}
          {state.hidden.length ? (
            <section className="graph-workspace-section">
              <h4>{t('hidden')}</h4>
              <button type="button" className="graph-link-row" onClick={() => setState((current) => ({ ...current, hidden: [] }))}>
                {t('showHidden', { count: state.hidden.length })}
              </button>
            </section>
          ) : null}
          <section className="graph-workspace-section graph-workspace-layout-section">
            <h4>{tc('layout')}</h4>
            <div className="ontology-hierarchy-gap-quick graph-workspace-layouts" role="group" aria-label={tc('layout')}>
              {EXPLORE_LAYOUTS.map((id) => (
                <button
                  key={id}
                  type="button"
                  className="ontology-quick-filter"
                  title={tl(`${id}.title`)}
                  aria-pressed={state.layout === id}
                  onClick={() => setState((current) => ({ ...current, layout: id as ExploreLayout }))}
                >
                  {tl(`${id}.label`)}
                </button>
              ))}
            </div>
          </section>
        </aside>
      ) : null}

      <section className="graph-workspace-centre" aria-label={t('explore')}>
        {state.notice || truncated || (error && visible.nodes.length) || loading ? (
          <p className="graph-workspace-notice" role="status">
            {[
              loading ? t(`loading.${loading}`) : '',
              state.notice ? text(state.notice) : '',
              truncated ? t('relationsTruncated') : '',
              error && visible.nodes.length ? text(error) : '',
            ].filter(Boolean).join(' ')}
          </p>
        ) : null}
        <div className="graph-workspace-canvas">{canvas}</div>
        {/* The BFO categories show, with their colours, in the filters on the left. */}
        <ul className="graph-workspace-legend" aria-label={t('legend')}>
          <li className="graph-workspace-legend-note">{t('legendNote')}</li>
        </ul>
      </section>

      {selected && right ? (
        <aside className="graph-workspace-panel graph-workspace-right" aria-label={t('selectedInstance')}>
          <div className="graph-workspace-panel-head">
            <strong className="truncate" title={selected.label}>{selected.label}</strong>
            {onOpenIndividual ? (
              <button type="button" className="graph-icon-button" aria-label={t('openPageOf', { name: selected.label })} title={t('openPage')} onClick={() => onOpenIndividual(selected.id)}>
                <ArrowUpRight size={14} aria-hidden />
              </button>
            ) : null}
            <span className="flex-1" />
            <button type="button" className="graph-icon-button" aria-label={t('closeInspector')} onClick={() => setRight(false)}>
              <X size={14} aria-hidden />
            </button>
          </div>
          <p className="graph-workspace-meta">
            <span className="graph-check-swatch" style={{ background: bucketOf(selected.classUri).color }} />
            {selected.classLabel || t('noClass')} · {bfoBucketName(bucketOf(selected.classUri), text)}
          </p>
          <p className="graph-inspector-uri" title={selected.id}>
            {selected.id}
          </p>
          <div className="graph-workspace-actions">
            {selected.expanded ? (
              <button type="button" className="ontology-quick-filter" onClick={() => setState((current) => collapseIndividual(current, selected.id))}>
                {tc('collapse')}
              </button>
            ) : null}
            <button type="button" className="ontology-quick-filter" onClick={() => void expand(selected.id)}>
              {selected.expanded ? t('neighbours') : tc('expand')}
            </button>
            <button type="button" className="ontology-quick-filter" aria-pressed={state.pinned.includes(selected.id)} onClick={() => setState((current) => togglePinned(current, selected.id))}>
              <Pin size={12} aria-hidden /> {tc('pin')}
            </button>
            <button type="button" className="ontology-quick-filter" onClick={() => setState((current) => ({ ...current, focus: selected.id, layout: 'radial' }))}>
              <Crosshair size={12} aria-hidden /> {t('centre')}
            </button>
            <button type="button" className="ontology-quick-filter" onClick={() => setState((current) => hideIndividual(current, selected.id))}>
              <EyeOff size={12} aria-hidden /> {tc('hide')}
            </button>
          </div>
          {hood && hood.uri === selected.id ? (
            <section className="graph-workspace-section" aria-label={t('neighbours')}>
              <h4>
                {t('neighbours')} <small>{format.number(hood.total)}</small>
              </h4>
              {hood.total > EXPLORE_BUDGET.autoNeighbors ? (
                <p className="graph-browser-muted">
                  {t('manyNeighbours', { total: hood.total, page: EXPLORE_BUDGET.neighborPage })}
                </p>
              ) : null}
              {hood.groups.map((group) => {
                const key = groupKey(group);
                const done = hood.loaded[key] ?? 0;
                return (
                  <div key={key} className="graph-neighbour-group">
                    <span title={group.predicate}>
                      {group.direction === 'out' ? '→' : '←'} {group.label}
                    </span>
                    <span className="graph-check-count">
                      {done ? `${format.number(Math.min(done, group.count))} / ` : ''}
                      {format.number(group.count)}
                    </span>
                    {done < group.count ? (
                      <button type="button" className="graph-link-row" disabled={hood.loading === key} onClick={() => void loadGroup(group)}>
                        {hood.loading === key ? tc('loading') : done ? tc('next') : t('load')}
                      </button>
                    ) : null}
                  </div>
                );
              })}
              {hood.error ? <p className="text-xs text-destructive">{text(hood.error)}</p> : null}
            </section>
          ) : null}
          {workspaceId ? (
            <div className="graph-workspace-inspector">
              <InstanceInspector
                key={selected.id}
                headless
                instance={{ uri: selected.id, label: selected.label, class_uri: selected.classUri, class_label: selected.classLabel }}
                graphUri={graphUri}
                graphLabel={graphLabel}
                workspaceId={workspaceId}
                onClose={() => select(null)}
                onSelectInstance={(instance) => {
                  setState((current) => ({
                    ...addToExploration(current, [{ uri: instance.uri, label: instance.label, class_uri: instance.class_uri, class_label: instance.class_label }], []),
                    selected: instance.uri,
                  }));
                }}
              />
            </div>
          ) : null}
        </aside>
      ) : null}
    </div>
    </>
  );
}

/** Find an individual of the graph by its label or IRI (the server's search, 10 at a time). */
function IndividualSearch({
  read,
  onPick,
}: {
  read: <T>(kind: 'network' | 'neighbors' | 'instances', body: Record<string, unknown>, signal: AbortSignal) => Promise<T>;
  onPick: (item: ReadIndividual) => void;
}) {
  const t = useTranslations('graph.exploreMode');
  const tCommon = useTranslations('common');
  const [text, setText] = useState('');
  const [hits, setHits] = useState<ReadIndividual[] | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const needle = text.trim();
    if (needle.length < 2) {
      setHits(null);
      return;
    }
    const controller = new AbortController();
    const id = window.setTimeout(() => {
      setBusy(true);
      read<{ items: ReadIndividual[] }>('instances', { class_uris: [], search: needle, offset: 0, limit: 10 }, controller.signal)
        .then((page) => setHits(page.items))
        .catch(() => {
          if (!controller.signal.aborted) setHits([]);
        })
        .finally(() => {
          if (!controller.signal.aborted) setBusy(false);
        });
    }, 300);
    return () => {
      controller.abort();
      window.clearTimeout(id);
    };
  }, [text, read]);
  return (
    <div className="graph-workspace-search relative">
      <Search size={13} className="absolute left-2 top-1/2 -translate-y-1/2 text-muted-foreground" aria-hidden />
      <input value={text} onChange={(event) => setText(event.target.value)} placeholder={t('findInstance')} aria-label={t('findInstance')} className={NETWORK_SEARCH_INPUT} />
      {hits ? (
        <ul className="graph-workspace-hits" role="listbox" aria-label={t('instancesFound')}>
          {busy && !hits.length ? <li className="graph-browser-muted">{tCommon('searching')}</li> : null}
          {!busy && !hits.length ? <li className="graph-browser-muted">{t('noMatch')}</li> : null}
          {hits.map((item) => (
            <li key={item.uri}>
              <button
                type="button"
                role="option"
                aria-selected={false}
                onClick={() => {
                  onPick(item);
                  setText('');
                  setHits(null);
                }}
              >
                <strong>{item.label || item.uri}</strong>
                <span>{item.class_label}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
