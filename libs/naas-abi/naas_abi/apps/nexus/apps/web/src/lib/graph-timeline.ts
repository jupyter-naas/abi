/**
 * Network › Timeline (#2028): the individuals of a graph placed in time by the dates it carries.
 * The server says what a period knows of each (`status`); this file reads the dates to draw them.
 * A missing date is never filled in: an open side stays open, an individual without a date is apart.
 */
import type { DateTimeFormatOptions as DateOptions } from 'next-intl';
import type { Formatter } from '@/i18n/format';
import type { BfoBucketDef } from './bfo-buckets';
import type { ReadIndividual, ReadRelation } from './graph-exploration';
import type { ExplorerClass } from './graph-explorer';

/** `recorded`: when the record was made or changed; it never places an individual in time. */
export type DateKind = 'start' | 'end' | 'event' | 'recorded';
/** What a period says of an individual: in it, not certain, ruled out; `null`: no date, or no period. */
export type PeriodStatus = 'in' | 'maybe' | 'out' | null;

export interface TimelineDate {
  value: string;
  kind: DateKind;
  property: string;
  graph_uri: string;
}
export interface TimelineItem extends ReadIndividual {
  status: PeriodStatus;
  start: string | null;
  end: string | null;
  /** It ends before it starts. */
  contradictory: boolean;
  dates: TimelineDate[];
  date_count: number;
  /** When it was recorded, for an individual without a date and when asked: it places nothing. */
  recorded?: TimelineDate | null;
}
export interface TimelineAnswer {
  items: TimelineItem[];
  next_offset: number | null;
  /** Property IRI -> its label. */
  properties: Record<string, string>;
}
/** The dates a graph carries, counted with its figures (`overview.temporal`); `region`: read through a temporal region. */
export interface TemporalInventory {
  properties: Array<{ property: string; label: string; kind: DateKind; region: boolean; class: string; count: number; first: string; last: string }>;
  /** Class IRI -> its individuals placed in time. */
  dated: Record<string, number>;
  /** Those placed by the temporal region they occupy (BFO), without the dates they hold themselves. */
  by_region: Record<string, number>;
}

export type TimelineView = 'process' | 'network';
export interface TimelineState {
  view: TimelineView;
  /** The process timeline's period; an empty side is open. */
  from: string;
  to: string;
  /** The network's: one day, or the period above. */
  span: 'date' | 'period';
  at: string;
  /** Classes left out. */
  hidden: string[];
  /** Show the dates the individuals hold themselves too, not only their temporal region's (BFO). */
  own: boolean;
  /** Show when the individuals without a date were recorded. */
  recorded: boolean;
}
export const emptyTimeline = (): TimelineState => ({ view: 'process', from: '', to: '', span: 'date', at: '', hidden: [], own: false, recorded: false });

/** What one read asks for. */
export const TIMELINE_PAGE = 100;

// ── Dates ────────────────────────────────────────────────────────────────────

type Precision = 'year' | 'month' | 'day' | 'time';
interface Span {
  low: number;
  high: number;
  precision: Precision;
}
const WRITTEN = /^(\d{4})(?:-(\d{2})(?:-(\d{2})([T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?)?)?(Z|[+-]\d{2}:?\d{2})?$/;

/** The first and the last millisecond a written date may mean (a day is all of it), in UTC. */
export function dateSpan(value: string | null | undefined): Span | null {
  const found = WRITTEN.exec(value?.trim() ?? '');
  if (!found) return null;
  const [, year, month, day, clock, zone] = found;
  if (clock) {
    const at = Date.parse(`${year}-${month}-${day}T${clock.slice(1)}${zone ? zone.replace(/^([+-]\d{2}):?(\d{2})$/, '$1:$2') : 'Z'}`);
    return Number.isNaN(at) ? null : { low: at, high: at, precision: 'time' };
  }
  const low = Date.parse(`${year}-${month ?? '01'}-${day ?? '01'}T00:00:00Z`);
  // `Date.parse` moves an impossible day (31 April) to the next month.
  if (Number.isNaN(low) || (day && new Date(low).getUTCDate() !== Number(day))) return null;
  const next = new Date(low);
  if (day) next.setUTCDate(next.getUTCDate() + 1);
  else if (month) next.setUTCMonth(next.getUTCMonth() + 1);
  else next.setUTCFullYear(next.getUTCFullYear() + 1);
  return { low, high: next.getTime() - 1, precision: day ? 'day' : month ? 'month' : 'year' };
}

const PRECISION_FORMAT: Record<Precision, DateOptions> = {
  year: { year: 'numeric' },
  month: { year: 'numeric', month: 'long' },
  day: { dateStyle: 'medium' },
  time: { dateStyle: 'medium', timeStyle: 'short' },
};

/** A date in the page's language, no more precise than it is written; as written when it is none. */
export function writtenDate(format: Pick<Formatter, 'dateTime'>, value: string): string {
  const span = dateSpan(value);
  return span ? format.dateTime(new Date(span.low), { ...PRECISION_FORMAT[span.precision], timeZone: 'UTC' }) : value;
}

/** A whole day from a date field: not one whose year is still being typed. */
const isDay = (value: string) => /^[1-9]\d{3}-\d{2}-\d{2}$/.test(value);
export const today = (now: number = Date.now()) => new Date(now).toISOString().slice(0, 10);

/** The period a view reads: `null` while its fields hold none that can be read. */
export function readPeriod(state: TimelineState): { from_date?: string; to_date?: string } | null {
  if (state.view === 'network' && state.span === 'date') {
    const at = state.at || today();
    return isDay(at) ? { from_date: at, to_date: at } : null;
  }
  const { from, to } = state;
  if ((from && !isDay(from)) || (to && !isDay(to)) || (from && to && from > to)) return null;
  return { ...(from ? { from_date: from } : {}), ...(to ? { to_date: to } : {}) };
}

// ── The axis and its rows ────────────────────────────────────────────────────

export interface TimelineAxis {
  low: number;
  high: number;
  /** `x`: in % from the axis's first moment. */
  marks: Array<{ at: number; x: number }>;
  format: DateOptions;
}
const HOUR = 3_600_000;
const DAY = 24 * HOUR;
type Step = { unit: 'hour' | 'day' | 'month' | 'year'; by: number; size: number };
const STEPS: Step[] = [
  { unit: 'hour', by: 1, size: HOUR },
  { unit: 'hour', by: 6, size: 6 * HOUR },
  { unit: 'day', by: 1, size: DAY },
  { unit: 'day', by: 7, size: 7 * DAY },
  { unit: 'month', by: 1, size: 30 * DAY },
  { unit: 'month', by: 3, size: 91 * DAY },
  ...[1, 2, 5, 10, 20, 50, 100, 500].map((by) => ({ unit: 'year' as const, by, size: by * 365 * DAY })),
];
const MAX_MARKS = 9;
const MARK_FORMAT: Record<Step['unit'], DateOptions> = {
  hour: { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' },
  day: { month: 'short', day: 'numeric' },
  month: { month: 'short', year: 'numeric' },
  year: { year: 'numeric' },
};

function marksOf(low: number, high: number, { unit, by }: Step): number[] {
  const at = new Date(low);
  if (unit === 'hour') at.setUTCHours(Math.floor(at.getUTCHours() / by) * by, 0, 0, 0);
  else at.setUTCHours(0, 0, 0, 0);
  if (unit === 'month') at.setUTCMonth(Math.floor(at.getUTCMonth() / by) * by, 1);
  if (unit === 'year') at.setUTCFullYear(Math.floor(at.getUTCFullYear() / by) * by, 0, 1);
  const found: number[] = [];
  while (at.getTime() <= high) {
    if (at.getTime() >= low) found.push(at.getTime());
    if (unit === 'hour') at.setUTCHours(at.getUTCHours() + by);
    else if (unit === 'day') at.setUTCDate(at.getUTCDate() + by);
    else if (unit === 'month') at.setUTCMonth(at.getUTCMonth() + by);
    else at.setUTCFullYear(at.getUTCFullYear() + by);
  }
  return found;
}

/** What a row has to show: its dates or, for want of any, when it was recorded. */
export const shownDates = (item: TimelineItem) => (item.recorded ? [item.recorded] : item.dates);

/** From the first to the last date of the rows, or as far as the period says; `null` without a row. */
export function timelineAxis(items: TimelineItem[], from: string, to: string): TimelineAxis | null {
  const spans = items.flatMap((item) => shownDates(item).map((date) => dateSpan(date.value))).filter((span): span is Span => span !== null);
  const since = isDay(from) ? dateSpan(from) : null;
  const until = isDay(to) ? dateSpan(to) : null;
  if (!spans.length) return null;
  const first = since?.low ?? spans.reduce((least, span) => Math.min(least, span.low), until?.low ?? Infinity);
  const last = until?.high ?? spans.reduce((most, span) => Math.max(most, span.high), since?.high ?? -Infinity);
  const room = Math.max((last - first) * 0.03, HOUR);
  const low = since ? first : first - room;
  const high = until ? last : last + room;
  const step = STEPS.find((item) => (high - low) / item.size <= MAX_MARKS) ?? STEPS[STEPS.length - 1];
  return {
    low,
    high,
    marks: marksOf(low, high, step).map((at) => ({ at, x: axisPosition(at, { low, high }) })),
    format: { ...MARK_FORMAT[step.unit], timeZone: 'UTC' },
  };
}

/** Where a moment stands on the axis, in %. */
export const axisPosition = (at: number, { low, high }: Pick<TimelineAxis, 'low' | 'high'>) => ((at - low) / (high - low)) * 100;
const within = (value: number) => Math.min(100, Math.max(0, value));

interface RowShape {
  /** Its interval, in % of the axis; an open side is not stated, and drawn to the axis's end. */
  bar: { x: number; width: number; openStart: boolean; openEnd: boolean } | null;
  /** Its events, when it was recorded, and the two dates of an interval that ends before it starts. */
  points: Array<{ x: number; width: number; value: string }>;
}

export function rowShape(item: TimelineItem, axis: TimelineAxis): RowShape {
  const start = dateSpan(item.start);
  const end = dateSpan(item.end);
  let bar: RowShape['bar'] = null;
  if ((start || end) && !item.contradictory) {
    const x = start ? within(axisPosition(start.low, axis)) : 0;
    const until = end ? within(axisPosition(end.high, axis)) : 100;
    if (until > x) bar = { x, width: until - x, openStart: !start, openEnd: !end };
  }
  const points = shownDates(item)
    .filter((date) => date.kind === 'event' || date.kind === 'recorded' || item.contradictory)
    .flatMap(({ value }) => {
      const span = dateSpan(value);
      if (!span || span.high < axis.low || span.low > axis.high) return [];
      const x = within(axisPosition(span.low, axis));
      return [{ x, width: within(axisPosition(span.high, axis)) - x, value }];
    });
  return { bar, points };
}

/** Rows by class, the processes' first, in the order they were read. */
export function timelineGroups(items: TimelineItem[], bucketOf: (classUri: string) => BfoBucketDef, labels: Map<string, string> = new Map()) {
  const groups = new Map<string, { classUri: string; label: string; bucket: BfoBucketDef; items: TimelineItem[] }>();
  for (const item of items) {
    const classUri = item.class_uri ?? '';
    const group = groups.get(classUri) ?? { classUri, label: labels.get(classUri) || item.class_label || '', bucket: bucketOf(classUri), items: [] };
    group.items.push(item);
    groups.set(classUri, group);
  }
  return [...groups.values()].sort((a, b) => Number(isProcess(b.bucket)) - Number(isProcess(a.bucket)) || a.label.localeCompare(b.label));
}

// ── What the graph carries ───────────────────────────────────────────────────

const isProcess = (bucket: BfoBucketDef) => bucket.type === 'Process';
/** Regions and instants say when: they are not what happens. */
const isTime = (bucket: BfoBucketDef) => bucket.type === 'Temporal Region';

interface TimelineClass {
  uri: string;
  label: string;
  dated: number;
  bucket: BfoBucketDef;
}
/** The classes the timeline is about: those a date places in time, and every process; with `recorded`, those whose individuals were only recorded too. */
export function timelineClasses(classes: ExplorerClass[], inventory: TemporalInventory | null | undefined, labels: Map<string, string>, bucketOf: (classUri: string) => BfoBucketDef, { own, recorded }: Pick<TimelineState, 'own' | 'recorded'>): TimelineClass[] {
  const dated = own ? inventory?.dated : inventory?.by_region;
  const also = new Set(recorded ? inventory?.properties.filter((item) => item.kind === 'recorded').map((item) => item.class) : []);
  return classes
    .filter((item) => item.count > 0)
    .map((item) => ({ uri: item.uri, label: labels.get(item.uri) ?? item.label, dated: dated?.[item.uri] ?? 0, bucket: bucketOf(item.uri) }))
    .filter((item) => !isTime(item.bucket) && (item.dated > 0 || isProcess(item.bucket) || also.has(item.uri)))
    .sort((a, b) => Number(isProcess(b.bucket)) - Number(isProcess(a.bucket)) || b.dated - a.dated || a.label.localeCompare(b.label));
}

/** Whether some individuals are dated by a property of their own alone; unknown is taken as yes. */
export const hasOwnDates = (inventory: TemporalInventory | null) => !inventory || Object.entries(inventory.dated).some(([uri, count]) => count > (inventory.by_region[uri] ?? 0));

/**
 * The families of dates, never mixed: how long a process ran is not how long a role was valid.
 * `interval`: a class no ontology describes here, so neither can be said.
 */
type DateFamily = 'process' | 'validity' | 'interval' | 'event' | 'recorded';
export const DATE_FAMILIES: DateFamily[] = ['process', 'validity', 'interval', 'event', 'recorded'];
interface InventoryEntry {
  property: string;
  label: string;
  first: string;
  last: string;
  classes: Array<{ uri: string; count: number }>;
}

/** The dates a graph carries, by family: those of the regions, with `own` those the individuals hold, and the recorded ones. */
export function inventoryFamilies(inventory: TemporalInventory, bucketOf: (classUri: string) => BfoBucketDef, own: boolean): Record<DateFamily, InventoryEntry[]> {
  const found = Object.fromEntries(DATE_FAMILIES.map((family) => [family, new Map()])) as Record<DateFamily, Map<string, InventoryEntry>>;
  for (const item of inventory.properties) {
    const bucket = bucketOf(item.class);
    // When a region or an instant was recorded says nothing of the graph's individuals.
    if (isTime(bucket)) continue;
    if (item.kind !== 'recorded' && !own && !item.region) continue;
    const family: DateFamily = item.kind === 'event' || item.kind === 'recorded' ? item.kind : isProcess(bucket) ? 'process' : bucket.type === 'Unknown' ? 'interval' : 'validity';
    const entry = found[family].get(item.property);
    if (!entry) {
      found[family].set(item.property, { property: item.property, label: item.label, first: item.first, last: item.last, classes: [{ uri: item.class, count: item.count }] });
      continue;
    }
    if (item.first < entry.first) entry.first = item.first;
    if (item.last > entry.last) entry.last = item.last;
    const known = entry.classes.find((cls) => cls.uri === item.class);
    if (known) known.count += item.count;
    else entry.classes.push({ uri: item.class, count: item.count });
  }
  return Object.fromEntries(DATE_FAMILIES.map((family) => [family, [...found[family].values()]])) as Record<DateFamily, InventoryEntry[]>;
}

// ── The network at a date ────────────────────────────────────────────────────

export interface NetworkAnswer {
  items: ReadIndividual[];
  neighbors: ReadIndividual[];
  relations: ReadRelation[];
  relations_truncated?: boolean;
}
/** How an individual drawn stands to the period: `undated` says nothing of it, either way. */
export type Standing = 'in' | 'maybe' | 'undated';
interface TemporalNetwork {
  nodes: Array<ReadIndividual & { standing: Standing }>;
  relations: ReadRelation[];
  /** Neighbours left out: their dates rule them out. */
  out: number;
}

/** Whether an individual is drawn: a region says when and is not one of them, nor is a hidden class's. */
export const isShown = (item: ReadIndividual, hidden: string[], bucketOf: (classUri: string) => BfoBucketDef) =>
  !isTime(bucketOf(item.class_uri ?? '')) && !hidden.includes(item.class_uri ?? '');

/**
 * The individuals the period keeps and what they are linked to. A neighbour its own dates rule
 * out is left out; one without a date is kept and said undated.
 */
export function temporalNetwork(items: Map<string, TimelineItem>, answer: NetworkAnswer, hidden: string[], bucketOf: (classUri: string) => BfoBucketDef): TemporalNetwork {
  const nodes = new Map<string, ReadIndividual & { standing: Standing }>();
  let out = 0;
  for (const item of [...answer.items, ...answer.neighbors]) {
    const row = items.get(item.uri);
    // Of several classes, the one its row was kept for: the network's read may name a hidden one.
    const node = row ? { ...item, class_uri: row.class_uri, class_label: row.class_label } : item;
    if (nodes.has(node.uri) || !isShown(node, hidden, bucketOf)) continue;
    if (row?.status === 'out') out += 1;
    else nodes.set(node.uri, { ...node, standing: row?.status ?? 'undated' });
  }
  return { nodes: [...nodes.values()], relations: answer.relations.filter((item) => nodes.has(item.source) && nodes.has(item.target)), out };
}
