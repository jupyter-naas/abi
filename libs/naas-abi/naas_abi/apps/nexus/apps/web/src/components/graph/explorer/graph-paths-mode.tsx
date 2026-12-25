'use client';

/**
 * Network › Paths (#2027): how two individuals are connected. The person picks both ends, the
 * server searches within its bounds, and the paths show as a graph and as a list: opening one
 * draws it alone. What cut the search (hubs, limits, time) is said above the graph.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from 'react';
import { useTranslations } from 'next-intl';
import { ArrowDown, ArrowUp, ArrowUpDown, ArrowUpRight, SlidersHorizontal, X } from 'lucide-react';
import { ToolbarButton } from '@/components/database-view/primitives';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { readGraph } from '@/hooks/use-graph-request';
import { failureText, msg, useText, type Text } from '@/i18n/message';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import { explorerRequest, type ExplorerRead, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { toggleIn, type ExplorationState, type ReadIndividual } from '@/lib/graph-exploration';
import {
  HUB_LIMIT,
  PATH_DEPTHS,
  PATH_DIRECTIONS,
  canSearch,
  emptyPathsOptions,
  pathEdges,
  pathLayout,
  pathsBody,
  relationTaken,
  type FoundPath,
  type PathsAnswer,
  type PathsOptions,
} from '@/lib/graph-paths';
import { InstanceInspector } from '../instance-inspector';
import { FacetHead } from './graph-facet-head';
import { GraphFlowCanvas, type CanvasNode } from './graph-flow-canvas';
import type { NetworkBarSlots } from './graph-network-bar';
import { IndividualHits, useIndividualHits, type ReadExplorer } from './individual-search';

export function GraphPathsMode({
  bar,
  target,
  graphUri,
  graphLabel,
  bucketOf,
  relationTypes,
  state,
  setState,
  onOpenIndividual,
}: {
  bar: (slots?: NetworkBarSlots) => ReactNode;
  target: KnowledgeGraphTarget;
  graphUri: string;
  graphLabel: string;
  bucketOf: (classUri: string) => BfoBucketDef;
  /** The graph's relationships, the most used first (the read model's). */
  relationTypes: Array<{ uri: string; label: string }>;
  state: ExplorationState;
  setState: Dispatch<SetStateAction<ExplorationState>>;
  onOpenIndividual?: (uri: string) => void;
}) {
  const t = useTranslations('graph.pathsMode');
  const tc = useTranslations('common');
  const text = useText();
  const workspaceId = target.scope === 'workspace' ? target.workspaceId : '';
  // The individual selected in Explore is the first end offered.
  const explored = state.selected ? state.nodes[state.selected] : undefined;
  const draft =
    state.paths?.draft ??
    emptyPathsOptions(explored ? { uri: explored.id, label: explored.label, class_uri: explored.classUri, class_label: explored.classLabel } : null);
  const asked = state.paths?.asked ?? null;
  const setDraft = (change: Partial<PathsOptions>) => setState((current) => ({ ...current, paths: { draft: { ...draft, ...change }, asked } }));

  const [options, setOptions] = useState(true);
  const [answer, setAnswer] = useState<PathsAnswer | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const [shown, setShown] = useState<number | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  const read = useCallback<ReadExplorer>(
    <T,>(kind: ExplorerRead, body: Record<string, unknown>, signal: AbortSignal) => {
      const request = explorerRequest(target, kind, { graph_uris: [graphUri], ...body });
      return readGraph<T>(request.endpoint, JSON.stringify(request.body), signal);
    },
    [target, graphUri],
  );

  const running = useRef<AbortController | null>(null);
  const search = useCallback(
    async (wanted: PathsOptions, force: boolean) => {
      running.current?.abort();
      const controller = new AbortController();
      running.current = controller;
      setLoading(true);
      setError(null);
      setAnswer(null);
      setShown(null);
      setSelected(null);
      try {
        const request = explorerRequest(target, 'paths', { graph_uris: [graphUri], ...pathsBody(wanted) });
        const found = await readGraph<PathsAnswer>(request.endpoint, JSON.stringify(request.body), controller.signal, force);
        if (!controller.signal.aborted) setAnswer(found);
      } catch (reason) {
        if (!controller.signal.aborted) setError(failureText(reason, msg('graph.pathsMode.failed')));
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    },
    [target, graphUri],
  );
  // Back on the tab: the paths of the last search again (from the page's cache when it still holds them).
  useEffect(() => {
    if (asked) void search(asked, false);
    return () => running.current?.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per graph; a new search runs from its button
  }, [graphUri]);

  const find = () => {
    setState((current) => ({ ...current, paths: { draft, asked: draft } }));
    void search(draft, true);
  };

  const individuals = useMemo(() => new Map((answer?.individuals ?? []).map((item) => [item.uri, item])), [answer]);
  const drawn = useMemo(() => (shown === null ? answer?.paths ?? [] : answer?.paths.slice(shown, shown + 1) ?? []), [answer, shown]);
  const positions = useMemo(() => pathLayout(drawn), [drawn]);
  const edges = useMemo(() => pathEdges(drawn), [drawn]);
  const nodes = useMemo<CanvasNode[]>(
    () =>
      Object.keys(positions).map((id) => {
        const item = individuals.get(id);
        const bucket = bucketOf(item?.class_uri ?? '');
        return { id, label: item?.label || id, detail: item?.class_label, image: item?.image, color: bucket.color, border: bucket.border };
      }),
    [positions, individuals, bucketOf],
  );
  const open = (index: number) => {
    setShown((current) => (current === index ? null : index));
    setSelected(null);
  };

  const inspected = selected ? individuals.get(selected) : undefined;
  const cut = answer?.limits ?? [];
  // More paths than shown is no gap in the search; the others are.
  const incomplete = cut.some((limit) => limit !== 'paths');
  const notices = answer
    ? [
        answer.hub_count
          ? t('hubsSkipped', { count: answer.hub_count, limit: HUB_LIMIT, names: answer.hubs.slice(0, 3).map((hub) => hub.label || hub.uri).join(', ') })
          : '',
        cut.includes('neighbors') ? t('limits.neighbors') : '',
        cut.includes('timeout') || cut.includes('links') ? t('limits.stopped') : '',
      ].filter(Boolean)
    : [];

  let canvas;
  if (error) canvas = <Notice tone="error">{text(error)}</Notice>;
  else if (loading) canvas = <Loading label={t('searching')} />;
  else if (!answer) canvas = <p className="graph-paths-empty">{t('start')}</p>;
  else if (!answer.paths.length) canvas = <p className="graph-paths-empty">{incomplete ? t('noneWithinLimits') : t('none', { depth: asked?.depth ?? draft.depth })}</p>;
  else
    canvas = (
      <GraphFlowCanvas
        nodes={nodes}
        edges={edges}
        positions={positions}
        selectedId={selected}
        showEdgeLabels
        minimap={false}
        fitKey={`${shown ?? 'all'}:${nodes.length}`}
        onSelect={setSelected}
        ariaLabel={t('canvasLabel')}
      />
    );

  return (
    <>
      {bar({
        count: answer?.paths.length ? t('count', { count: answer.paths.length }) : undefined,
        tools: (
          <ToolbarButton active={options} title={t('options')} aria-label={t('options')} aria-pressed={options} onClick={() => setOptions((value) => !value)}>
            <SlidersHorizontal size={13} aria-hidden />
          </ToolbarButton>
        ),
      })}
      <div className="graph-workspace-body" data-mode="paths">
        {options ? (
          <aside className="graph-workspace-panel graph-workspace-left" aria-label={t('options')}>
            <div className="graph-paths-ends">
              <EndPicker label={t('from')} read={read} value={draft.source} bucketOf={bucketOf} onChange={(source) => setDraft({ source })} />
              <button
                type="button"
                className="graph-icon-button"
                title={t('swap')}
                aria-label={t('swap')}
                disabled={!draft.source && !draft.target}
                onClick={() => setDraft({ source: draft.target, target: draft.source })}
              >
                <ArrowUpDown size={14} aria-hidden />
              </button>
              <EndPicker label={t('to')} read={read} value={draft.target} bucketOf={bucketOf} onChange={(end) => setDraft({ target: end })} />
            </div>
            {draft.source && draft.source.uri === draft.target?.uri ? <p className="graph-browser-muted">{t('sameEnds')}</p> : null}
            <Button size="sm" disabled={!canSearch(draft) || loading} onClick={find}>
              {t('find')}
            </Button>
            <section className="graph-workspace-section">
              <h4>{t('depth')}</h4>
              <div className="ontology-hierarchy-gap-quick graph-workspace-layouts" role="group" aria-label={t('depth')}>
                {PATH_DEPTHS.map((depth) => (
                  <button key={depth} type="button" className="ontology-quick-filter" aria-pressed={draft.depth === depth} onClick={() => setDraft({ depth })}>
                    {depth}
                  </button>
                ))}
              </div>
            </section>
            <section className="graph-workspace-section">
              <h4>{t('direction.title')}</h4>
              {PATH_DIRECTIONS.map((direction) => (
                <label key={direction} className="graph-check">
                  <input type="radio" name="path-direction" checked={draft.direction === direction} onChange={() => setDraft({ direction })} />
                  {t(`direction.${direction}`)}
                </label>
              ))}
            </section>
            <section className="graph-workspace-section">
              <h4>{t('hubs')}</h4>
              <label className="graph-check" title={t('skipHubsTitle', { limit: HUB_LIMIT })}>
                <input type="checkbox" checked={draft.skipHubs} onChange={() => setDraft({ skipHubs: !draft.skipHubs })} />
                {t('skipHubs')}
              </label>
            </section>
            {relationTypes.length ? (
              <section className="graph-workspace-section">
                <FacetHead
                  title={t('relationships')}
                  all={!draft.relations.only && !draft.relations.uris.length}
                  none={draft.relations.only && !draft.relations.uris.length}
                  onAll={() => setDraft({ relations: { only: false, uris: [] } })}
                  onNone={() => setDraft({ relations: { only: true, uris: [] } })}
                />
                {relationTypes.map((item) => (
                  <label key={item.uri} className="graph-check" title={item.uri}>
                    <input
                      type="checkbox"
                      checked={relationTaken(draft, item.uri)}
                      onChange={() => setDraft({ relations: { ...draft.relations, uris: toggleIn(draft.relations.uris, item.uri) } })}
                    />
                    <span className="graph-check-label">{item.label}</span>
                  </label>
                ))}
              </section>
            ) : null}
          </aside>
        ) : null}

        <section className="graph-workspace-centre" aria-label={t('graph')}>
          {notices.length ? (
            <p className="graph-workspace-notice" role="status">
              {notices.join(' ')}
            </p>
          ) : null}
          <div className="graph-workspace-canvas">{canvas}</div>
          <p className="graph-workspace-legend">{t('notCausal')}</p>
        </section>

        {inspected ? (
          <aside className="graph-workspace-panel graph-workspace-right" aria-label={t('selectedInstance')}>
            <div className="graph-workspace-panel-head">
              <strong dir="auto" className="truncate own-direction" title={inspected.label}>{inspected.label}</strong>
              {onOpenIndividual ? (
                <button type="button" className="graph-icon-button" aria-label={t('openPage')} title={t('openPage')} onClick={() => onOpenIndividual(inspected.uri)}>
                  <ArrowUpRight size={14} aria-hidden />
                </button>
              ) : null}
              <button type="button" className="graph-icon-button" aria-label={t('backToPaths')} title={t('backToPaths')} onClick={() => setSelected(null)}>
                <X size={14} aria-hidden />
              </button>
            </div>
            <p className="graph-workspace-meta">
              <span className="graph-check-swatch" style={{ background: bucketOf(inspected.class_uri ?? '').color }} />
              {[inspected.class_label, bfoBucketName(bucketOf(inspected.class_uri ?? ''), text)].filter(Boolean).join(' · ')}
            </p>
            {workspaceId ? (
              <div className="graph-workspace-inspector">
                <InstanceInspector
                  key={inspected.uri}
                  headless
                  instance={{ uri: inspected.uri, label: inspected.label ?? '', class_uri: inspected.class_uri ?? '', class_label: inspected.class_label ?? '' }}
                  graphUri={inspected.graph_uri || graphUri}
                  graphLabel={graphLabel}
                  workspaceId={workspaceId}
                  onClose={() => setSelected(null)}
                />
              </div>
            ) : null}
          </aside>
        ) : answer?.paths.length ? (
          <aside className="graph-workspace-panel graph-workspace-right" aria-label={t('list')}>
            <p className="graph-browser-muted">
              {t('fromGraph', { graph: graphLabel })} {cut.includes('paths') ? t('limits.paths', { count: answer.paths.length }) : ''}
            </p>
            <ol className="graph-paths-list">
              {answer.paths.map((path, index) => (
                <li key={path.nodes.join('|')}>
                  <button type="button" className="graph-paths-row" aria-pressed={shown === index} title={shown === index ? t('showAll') : t('showAlone')} onClick={() => open(index)}>
                    <PathChain path={path} individuals={individuals} bucketOf={bucketOf} />
                  </button>
                </li>
              ))}
            </ol>
          </aside>
        ) : null}
      </div>
    </>
  );
}

/** One path from top to bottom: its individuals, and between them the triples, each with its own way. */
function PathChain({ path, individuals, bucketOf }: { path: FoundPath; individuals: Map<string, ReadIndividual>; bucketOf: (classUri: string) => BfoBucketDef }) {
  const t = useTranslations('graph.pathsMode');
  return (
    <>
      <span className="graph-paths-hops">{t('hops', { count: path.hops.length })}</span>
      {path.nodes.map((id, index) => (
        <span key={id} className="graph-paths-step">
          {(index ? path.hops[index - 1] : []).map((triple) => {
            const down = triple.source === path.nodes[index - 1];
            const Way = down ? ArrowDown : ArrowUp;
            return (
              <span key={`${triple.source}|${triple.predicate}|${triple.graph_uri}`} className="graph-paths-triple" title={triple.predicate}>
                <Way size={12} role="img" aria-label={down ? t('forward') : t('backward')} />
                <span>{triple.label || triple.predicate}</span>
              </span>
            );
          })}
          <span className="graph-paths-node" title={id}>
            <span className="graph-check-swatch" style={{ background: bucketOf(individuals.get(id)?.class_uri ?? '').color }} />
            <span dir="auto" className="graph-check-label own-direction">{individuals.get(id)?.label || id}</span>
          </span>
        </span>
      ))}
    </>
  );
}

/** One end of the path: a search, then the individual picked. */
function EndPicker({
  label,
  read,
  value,
  bucketOf,
  onChange,
}: {
  label: string;
  read: ReadExplorer;
  value: ReadIndividual | null;
  bucketOf: (classUri: string) => BfoBucketDef;
  onChange: (item: ReadIndividual | null) => void;
}) {
  const t = useTranslations('graph.pathsMode');
  const te = useTranslations('graph.exploreMode');
  const [text, setText] = useState('');
  const { hits, busy } = useIndividualHits(read, text);
  return (
    <div className="graph-paths-end">
      <span className="graph-paths-end-label">{label}</span>
      {value ? (
        <span className="graph-paths-picked" title={value.uri}>
          <span className="graph-check-swatch" style={{ background: bucketOf(value.class_uri ?? '').color }} />
          <span dir="auto" className="graph-check-label own-direction">{value.label || value.uri}</span>
          <button type="button" className="graph-icon-button" aria-label={t('change', { name: value.label || value.uri })} onClick={() => onChange(null)}>
            <X size={13} aria-hidden />
          </button>
        </span>
      ) : (
        <>
          <input
            type="search"
            value={text}
            onChange={(event) => setText(event.target.value)}
            placeholder={te('findInstance')}
            aria-label={`${label}: ${te('findInstance')}`}
            className="h-8 w-full border bg-background px-2 text-xs focus:outline-none"
          />
          {hits ? (
            <IndividualHits
              hits={hits}
              busy={busy}
              onPick={(item) => {
                onChange(item);
                setText('');
              }}
            />
          ) : null}
        </>
      )}
    </div>
  );
}
