'use client';

/**
 * Network › Timeline (#2028): the graph's individuals in time, from the dates it carries. Two
 * views of one selection: the process timeline (rows and intervals) and the network at a date or
 * over a period. The panel says which properties date the graph, each family apart; what was only
 * recorded or imported then is listed there and never placed in time. The temporal regions (BFO)
 * lead: the dates the individuals hold themselves, then the recorded ones of those that have no
 * other, are options, off.
 */
import { useCallback, useMemo, useState, type Dispatch, type ReactNode, type SetStateAction } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { SlidersHorizontal } from 'lucide-react';
import { ToolbarButton } from '@/components/database-view/primitives';
import { Input } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import { useText } from '@/i18n/message';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import { toggleIn, type ExplorationState } from '@/lib/graph-exploration';
import type { ExplorerOverview, KnowledgeGraphTarget } from '@/lib/graph-explorer';
import {
  DATE_FAMILIES,
  dateSpan,
  emptyTimeline,
  hasOwnDates,
  inventoryFamilies,
  readPeriod,
  shownDates,
  timelineAxis,
  timelineClasses,
  today,
  writtenDate,
  type TimelineItem,
  type TimelineState,
} from '@/lib/graph-timeline';
import { FacetHead } from './graph-facet-head';
import type { NetworkBarSlots } from './graph-network-bar';
import { GraphTimelineNetwork } from './graph-timeline-network';
import { GraphTimelineRows } from './graph-timeline-rows';
import { SelectedInstancePanel } from './selected-instance-head';
import { useExplorerRead } from './use-explorer-read';
import { useTimelinePages } from './use-timeline-pages';

const EMPTY = emptyTimeline();

/** A counted date is one the server read: its first moment. */
const dayOf = (value: string) => new Date(dateSpan(value)?.low ?? 0);

export function GraphTimelineMode({
  bar,
  target,
  graphUri,
  graphLabel,
  bucketOf,
  overview,
  labels,
  state,
  setState,
  onOpenIndividual,
}: {
  bar: (slots?: NetworkBarSlots) => ReactNode;
  target: KnowledgeGraphTarget;
  graphUri: string;
  graphLabel: string;
  bucketOf: (classUri: string) => BfoBucketDef;
  overview: ExplorerOverview | null;
  /** Class IRI -> label (the catalog's). */
  labels: Map<string, string>;
  state: ExplorationState;
  setState: Dispatch<SetStateAction<ExplorationState>>;
  onOpenIndividual?: (uri: string) => void;
}) {
  const t = useTranslations('graph.timelineMode');
  const text = useText();
  const format = useFormatter();
  const workspaceId = target.scope === 'workspace' ? target.workspaceId : '';
  const asked = state.timeline ?? EMPTY;
  const set = (change: Partial<TimelineState>) => {
    setSelected(null);
    setState((current) => ({ ...current, timeline: { ...(current.timeline ?? EMPTY), ...change } }));
  };
  const [options, setOptions] = useState(true);
  const [selected, setSelected] = useState<TimelineItem | null>(null);
  const toggle = useCallback((item: TimelineItem) => setSelected((current) => (current?.uri === item.uri ? null : item)), []);
  const read = useExplorerRead(target, graphUri);

  const inventory = overview?.temporal ?? null;
  const isNetwork = asked.view === 'network';
  const own = asked.own;
  const recorded = asked.recorded && !isNetwork;
  const classes = useMemo(() => timelineClasses(overview?.classes ?? [], inventory, labels, bucketOf, { own, recorded }), [overview, inventory, labels, bucketOf, own, recorded]);
  // Sorted: another order of the same classes reads nothing again.
  const shown = useMemo(() => classes.filter((item) => !asked.hidden.includes(item.uri)).map((item) => item.uri).sort(), [classes, asked.hidden]);
  const all = shown.length === classes.length;
  const period = readPeriod(asked);
  // Every class ticked asks for no class: a class its graph dates and the figures miss still shows.
  // It then waits for no figure either, only for the classes when some are hidden.
  const placed = period && { ...period, own_dates: own };
  const wanted = placed && (overview ? all || shown.length : !asked.hidden.length) ? { ...placed, ...(all ? {} : { class_uris: shown }) } : null;
  const dated = useTimelinePages(read, wanted);
  const undated = useTimelinePages(read, wanted && !isNetwork && shown.length ? { undated: true, class_uris: shown, ...(recorded ? { recorded: true } : {}) } : null);
  // The same rows as long as the undated ones have nothing to draw: the axis, and every row, stay.
  const drawn = useMemo(() => (recorded ? [...dated.items, ...undated.items] : dated.items), [recorded, dated.items, undated.items]);
  const axis = useMemo(() => timelineAxis(drawn, asked.from, asked.to), [drawn, asked.from, asked.to]);
  const families = useMemo(() => (inventory ? inventoryFamilies(inventory, bucketOf, own) : null), [inventory, bucketOf, own]);
  const names = { ...undated.properties, ...dated.properties };

  const count = dated.loading || !dated.items.length ? undefined : t(dated.hasMore ? 'countMore' : 'count', { count: dated.items.length });
  const dateField = (label: string, value: string, onChange: (value: string) => void) => (
    <label className="graph-timeline-field">
      {label}
      <Input type="date" className="h-7 w-auto px-1.5 text-xs" value={value} max="9999-12-31" onChange={(event) => onChange(event.target.value)} />
    </label>
  );

  let content;
  if (!overview && !dated.items.length && !dated.error) content = <Loading label={t('loading')} />;
  else if (!placed) content = <p className="ontology-dashboard-state graph-paths-empty">{t('badPeriod')}</p>;
  else if (!wanted) content = <p className="ontology-dashboard-state graph-paths-empty">{t('noClassPicked')}</p>;
  else if (isNetwork)
    content = <GraphTimelineNetwork read={read} kept={dated} placed={placed} hidden={asked.hidden} bucketOf={bucketOf} labels={labels} selected={selected?.uri ?? null} onSelect={setSelected} />;
  else if (dated.error) content = <Notice tone="error">{text(dated.error)}</Notice>;
  else if (dated.loading && !dated.items.length) content = <Loading label={t('loading')} />;
  else
    content = (
      <>
        {dated.items.length ? null : (
          <div className="ontology-dashboard-state graph-paths-empty">
            <p>{t(asked.from || asked.to ? 'noneInPeriod' : own ? 'none' : 'noneByRegion')}</p>
            {!own && hasOwnDates(inventory) ? (
              <button type="button" className="graph-link-row" onClick={() => set({ own: true })}>
                {t('showOwn')}
              </button>
            ) : null}
          </div>
        )}
        {undated.error ? <Notice tone="error">{text(undated.error)}</Notice> : null}
        <GraphTimelineRows dated={dated} undated={undated} axis={axis} bucketOf={bucketOf} labels={labels} selected={selected?.uri ?? null} onSelect={toggle} />
      </>
    );

  return (
    <>
      {bar({
        count,
        tools: (
          <ToolbarButton active={options} title={t('options')} aria-label={t('options')} aria-pressed={options} onClick={() => setOptions((value) => !value)}>
            <SlidersHorizontal size={13} aria-hidden />
          </ToolbarButton>
        ),
      })}
      <div className="graph-workspace-body" data-mode="timeline">
        {options ? (
          <aside className="graph-workspace-panel graph-workspace-left" aria-label={t('options')}>
            <section className="graph-workspace-section">
              <h4>{t('shownDates')}</h4>
              <label className="graph-check" title={t('regionsHint')}>
                <input type="checkbox" checked disabled />
                <span className="graph-check-label">{t('regions')}</span>
              </label>
              <label className="graph-check" title={t('ownHint')}>
                <input type="checkbox" checked={own} onChange={() => set({ own: !own })} />
                <span className="graph-check-label">{t('own')}</span>
              </label>
              {isNetwork || !families?.recorded.length ? null : (
                <label className="graph-check" title={t('recordedOptionHint')}>
                  <input type="checkbox" checked={recorded} onChange={() => set({ recorded: !recorded })} />
                  <span className="graph-check-label">{t('recordedOption')}</span>
                </label>
              )}
            </section>
            {classes.length ? (
              <section className="graph-workspace-section">
                <FacetHead title={t('classes')} all={all} none={!shown.length} onAll={() => set({ hidden: [] })} onNone={() => set({ hidden: classes.map((item) => item.uri) })} />
                {classes.map((item) => (
                  <label key={item.uri} className="graph-check" title={bfoBucketName(item.bucket, text)}>
                    <input type="checkbox" checked={!asked.hidden.includes(item.uri)} onChange={() => set({ hidden: toggleIn(asked.hidden, item.uri) })} />
                    <span className="graph-check-swatch" style={{ background: item.bucket.color }} />
                    <span className="graph-check-label">{item.label}</span>
                    {item.dated ? <span className="graph-check-count">{format.number(item.dated)}</span> : null}
                  </label>
                ))}
              </section>
            ) : null}
            {overview && !inventory ? <p className="graph-browser-muted">{t('notCounted')}</p> : null}
            {families
              ? DATE_FAMILIES.filter((family) => families[family].length && (recorded || family !== 'recorded')).map((family) => (
                  <section key={family} className="graph-workspace-section">
                    <h4>{t(`families.${family}`)}</h4>
                    {family === 'recorded' ? <p className="graph-browser-muted">{t('recordedHint')}</p> : null}
                    {families[family].map((entry) => (
                      <div
                        key={entry.property}
                        className="graph-timeline-property"
                        title={[entry.property, ...entry.classes.map((item) => `${labels.get(item.uri) ?? item.uri}: ${format.number(item.count)}`)].join('\n')}
                      >
                        <span className="graph-check-label">{names[entry.property] ?? entry.label}</span>
                        <span className="graph-check-count">{format.dateTimeRange(dayOf(entry.first), dayOf(entry.last), { year: 'numeric', timeZone: 'UTC' })}</span>
                      </div>
                    ))}
                  </section>
                ))
              : null}
          </aside>
        ) : null}

        <section className="graph-workspace-centre" aria-label={t('graph')}>
          <div className="graph-workspace-toolbar">
            <Tabs
              variant="segmented"
              label={t('view')}
              value={asked.view}
              onChange={(view) => set({ view })}
              items={[
                { id: 'process', label: t('views.process') },
                { id: 'network', label: t('views.network') },
              ]}
            />
            {isNetwork ? (
              <Tabs
                variant="segmented"
                label={t('when')}
                value={asked.span}
                onChange={(span) => set({ span })}
                items={[
                  { id: 'date', label: t('atDate') },
                  { id: 'period', label: t('overPeriod') },
                ]}
              />
            ) : null}
            {isNetwork && asked.span === 'date' ? (
              dateField(t('date'), asked.at || today(), (at) => set({ at }))
            ) : (
              <span className="graph-timeline-period">
                {dateField(t('from'), asked.from, (from) => set({ from }))}
                {dateField(t('to'), asked.to, (to) => set({ to }))}
                {asked.from || asked.to ? (
                  <button type="button" className="graph-link-row" onClick={() => set({ from: '', to: '' })}>
                    {t('clear')}
                  </button>
                ) : null}
              </span>
            )}
          </div>
          <div className="graph-timeline-content">{content}</div>
        </section>

        {selected ? (
          <SelectedInstancePanel
            instance={selected}
            classLabel={labels.get(selected.class_uri ?? '') || selected.class_label}
            bucket={bucketOf(selected.class_uri ?? '')}
            graphUri={graphUri}
            graphLabel={graphLabel}
            workspaceId={workspaceId}
            closeLabel={t('close')}
            onClose={() => setSelected(null)}
            onOpenIndividual={onOpenIndividual}
          >
            <section className="graph-workspace-section">
              <h4>{t('dates')}</h4>
              {selected.dates.length ? null : <p className="graph-browser-muted">{t(isNetwork && !own ? 'standing.noRegion' : 'undated')}</p>}
              {selected.contradictory ? <p className="graph-browser-muted">{t('contradictory')}</p> : null}
              {shownDates(selected).map((date) => (
                <div key={`${date.property}|${date.kind}|${date.value}|${date.graph_uri}`} className="graph-timeline-property" title={date.property}>
                  <span className="graph-check-label">{names[date.property] ?? inventory?.properties.find((item) => item.property === date.property)?.label ?? date.property}</span>
                  <span className="graph-check-count">{writtenDate(format, date.value)}</span>
                </div>
              ))}
              {selected.date_count > selected.dates.length ? <p className="graph-browser-muted">{t('moreDates', { count: selected.date_count - selected.dates.length })}</p> : null}
            </section>
          </SelectedInstancePanel>
        ) : null}
      </div>
    </>
  );
}
