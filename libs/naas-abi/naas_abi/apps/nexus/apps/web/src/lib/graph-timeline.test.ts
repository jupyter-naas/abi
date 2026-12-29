import { describe, expect, it } from 'vitest';
import { BFO_BUCKET_DEFS, type BfoBucketDef } from './bfo-buckets';
import {
  dateSpan,
  emptyTimeline,
  inventoryFamilies,
  readPeriod,
  rowShape,
  temporalNetwork,
  timelineAxis,
  timelineClasses,
  timelineGroups,
  writtenDate,
  type TemporalInventory,
  type TimelineDate,
  type TimelineItem,
} from './graph-timeline';
import { formatter } from '@/i18n/format';

const bucket = (type: string) => BFO_BUCKET_DEFS.find((item) => item.type === type) as BfoBucketDef;
const TYPES: Record<string, string> = { 'urn:Work': 'Process', 'urn:Region': 'Temporal Region', 'urn:Odd': 'Unknown' };
const bucketOf = (uri: string) => bucket(TYPES[uri] ?? 'Material Entity');
const at = (iso: string) => Date.parse(iso);

function item(uri: string, dates: Partial<Record<'start' | 'end' | 'event', string>>, more: Partial<TimelineItem> = {}): TimelineItem {
  const found = (Object.entries(dates) as [TimelineDate['kind'], string][]).map(([kind, value]) => ({ value, kind, property: `urn:${kind}`, graph_uri: 'urn:g' }));
  return { uri, class_uri: 'urn:Work', class_label: 'Work', status: null, start: dates.start ?? null, end: dates.end ?? null, contradictory: false, dates: found, date_count: found.length, ...more };
}

describe('dates', () => {
  it('reads a date as all the moments it may mean', () => {
    expect(dateSpan('2020')).toEqual({ low: at('2020-01-01T00:00:00Z'), high: at('2021-01-01T00:00:00Z') - 1, precision: 'year' });
    expect(dateSpan('2020-02')).toEqual({ low: at('2020-02-01T00:00:00Z'), high: at('2020-03-01T00:00:00Z') - 1, precision: 'month' });
    expect(dateSpan('2020-02-29')?.precision).toBe('day');
    const noon = at('2020-02-01T12:00:00Z');
    // Without a zone, UTC: never the browser's.
    for (const value of ['2020-02-01T12:00:00', '2020-02-01T14:00:00.000+02:00', '2020-02-01T07:00-0500']) expect(dateSpan(value)?.low).toBe(noon);
    for (const value of ['', null, '2021-02-29', '2020-13-01', '01/10/2019', 'soon']) expect(dateSpan(value)).toBeNull();
  });

  it('writes a date no more precisely than the graph does', () => {
    const format = formatter();
    expect(writtenDate(format, '2020')).toBe('2020');
    expect(writtenDate(format, '2020-02')).toBe('February 2020');
    expect(writtenDate(format, '2020-02-01')).toBe('Feb 1, 2020');
    expect(writtenDate(format, 'soon')).toBe('soon');
  });

  it('asks for a period only once it can be read', () => {
    const state = emptyTimeline();
    expect(readPeriod(state)).toEqual({});
    expect(readPeriod({ ...state, from: '2020-01-01' })).toEqual({ from_date: '2020-01-01' });
    expect(readPeriod({ ...state, from: '0002-01-01' })).toBeNull();
    expect(readPeriod({ ...state, from: '2021-01-01', to: '2020-01-01' })).toBeNull();
    expect(readPeriod({ ...state, view: 'network', at: '2020-05-01', from: '2000-01-01' })).toEqual({ from_date: '2020-05-01', to_date: '2020-05-01' });
    expect(readPeriod({ ...state, view: 'network', span: 'period', from: '2000-01-01' })).toEqual({ from_date: '2000-01-01' });
    // No day picked yet: today's network.
    expect(readPeriod({ ...state, view: 'network' })?.from_date).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });
});

describe('rows', () => {
  const axis = timelineAxis([item('a', { start: '2020-05-01' })], '2020-01-01', '2020-12-31');
  if (!axis) throw new Error('an axis for a period');

  it('spans the dates, or the period asked for', () => {
    expect(timelineAxis([], '2020-01-01', '2020-12-31')).toBeNull();
    const found = timelineAxis([item('a', { start: '2010-01-01', end: '2020-01-01' })], '', '');
    expect(found?.low).toBeLessThan(at('2010-01-01T00:00:00Z'));
    expect(found?.high).toBeGreaterThan(at('2020-01-01T23:59:59Z'));
    expect(found?.marks.map((mark) => new Date(mark.at).getUTCFullYear())).toEqual([2010, 2012, 2014, 2016, 2018, 2020]);
    expect(axis.low).toBe(at('2020-01-01T00:00:00Z'));
    expect(axis.marks[0]).toEqual({ at: axis.low, x: 0 });
    // One moment only still has an axis around it.
    expect(timelineAxis([item('a', { event: '2020-01-01T12:00:00Z' })], '', '')?.marks.length).toBeGreaterThan(0);
  });

  it('leaves a side that is not stated open', () => {
    expect(rowShape(item('a', { start: '2020-07-01' }), axis).bar).toMatchObject({ openStart: false, openEnd: true });
    const ended = rowShape(item('a', { end: '2020-07-01' }), axis).bar;
    expect(ended).toMatchObject({ x: 0, openStart: true, openEnd: false });
    expect(ended?.width).toBeCloseTo(50, 0);
    expect(rowShape(item('a', { start: '2010-01-01', end: '2030-01-01' }), axis).bar).toEqual({ x: 0, width: 100, openStart: false, openEnd: false });
  });

  it('draws events as points, and no interval that ends before it starts', () => {
    const event = rowShape(item('a', { event: '2020-07-01' }), axis);
    expect(event.bar).toBeNull();
    expect(event.points).toHaveLength(1);
    expect(rowShape(item('a', { event: '2019-07-01' }), axis).points).toEqual([]);
    const reversed = rowShape(item('a', { start: '2020-07-01', end: '2020-02-01' }, { contradictory: true }), axis);
    expect(reversed.bar).toBeNull();
    expect(reversed.points).toHaveLength(2);
  });

  it('groups by class, processes first', () => {
    const rows = [item('r', {}, { class_uri: 'urn:Letter', class_label: 'Letter' }), item('w', {})];
    expect(timelineGroups(rows, bucketOf).map((group) => group.label)).toEqual(['Work', 'Letter']);
    // Named as the panel names it, by the catalog when it knows the class.
    expect(timelineGroups(rows, bucketOf, new Map([['urn:Work', 'Act of working']]))[0].label).toBe('Act of working');
  });
});

describe('what a graph carries', () => {
  const entry = (property: string, kind: TemporalInventory['properties'][number]['kind'], cls: string, first = '2020-01-01', last = '2021-01-01') => ({ property, label: property, kind, region: cls === 'urn:Work' && kind !== 'recorded', class: cls, count: 2, first, last });
  const inventory: TemporalInventory = {
    dated: { 'urn:Work': 2, 'urn:Record': 1 },
    by_region: { 'urn:Work': 1 },
    properties: [
      entry('began', 'start', 'urn:Work'),
      entry('began', 'start', 'urn:Record', '2010-01-01'),
      entry('opened', 'start', 'urn:Odd'),
      entry('written', 'event', 'urn:Record'),
      entry('created', 'recorded', 'urn:Work'),
      entry('created', 'recorded', 'urn:Region', '1999-01-01'),
    ],
  };

  it('keeps a process, a validity, an event and a record apart', () => {
    const found = inventoryFamilies(inventory, bucketOf, true);
    expect(found.process.map((item) => [item.property, item.first])).toEqual([['began', '2020-01-01']]);
    expect(found.validity.map((item) => [item.property, item.first])).toEqual([['began', '2010-01-01']]);
    // Neither a process nor a validity: no ontology says what an Odd is.
    expect(found.interval.map((item) => item.property)).toEqual(['opened']);
    expect(found.event.map((item) => item.property)).toEqual(['written']);
    // When a region was recorded says nothing of the graph's individuals.
    expect(found.recorded).toEqual([{ property: 'created', label: 'created', first: '2020-01-01', last: '2021-01-01', classes: [{ uri: 'urn:Work', count: 2 }] }]);

    // Without the dates the individuals hold themselves, a process's included.
    const review = { ...entry('review', 'event', 'urn:Work'), region: false };
    const regions = inventoryFamilies({ ...inventory, properties: [...inventory.properties, review] }, bucketOf, false);
    expect(Object.entries(regions).flatMap(([family, entries]) => entries.map((item) => [family, item.property]))).toEqual([
      ['process', 'began'],
      ['recorded', 'created'],
    ]);
    // One property read both ways is one line, and one count per class.
    const both = inventoryFamilies({ ...inventory, properties: [entry('began', 'start', 'urn:Work'), { ...entry('began', 'start', 'urn:Work'), region: false }] }, bucketOf, true);
    expect(both.process[0].classes).toEqual([{ uri: 'urn:Work', count: 4 }]);
  });

  it('lists the dated classes and every process, never the regions', () => {
    const cls = (uri: string, count = 3) => ({ uri, label: uri, count, parents: [] });
    const classes = [cls('urn:Person'), cls('urn:Record'), cls('urn:Region'), cls('urn:Work'), cls('urn:Empty', 0)];
    expect(timelineClasses(classes, inventory, new Map([['urn:Work', 'Act of working']]), bucketOf, { own: true, recorded: false }).map((item) => [item.label, item.dated])).toEqual([
      ['Act of working', 2],
      ['urn:Record', 1],
    ]);
    // Without the dates the individuals hold themselves: what a region dates.
    expect(timelineClasses(classes, inventory, new Map(), bucketOf, { own: false, recorded: false }).map((item) => [item.uri, item.dated])).toEqual([['urn:Work', 1]]);
    // Not counted yet: the processes, whose dates are read all the same.
    expect(timelineClasses(classes, null, new Map(), bucketOf, { own: false, recorded: false }).map((item) => item.uri)).toEqual(['urn:Work']);
  });
});

describe('the network at a date', () => {
  it('leaves out what its dates rule out, and says what has none', () => {
    const answer = {
      items: [{ uri: 'job', class_uri: 'urn:Work' }],
      neighbors: [{ uri: 'alice' }, { uri: 'old' }, { uri: 'doubt' }, { uri: 'region', class_uri: 'urn:Region' }, { uri: 'hidden', class_uri: 'urn:Hidden' }],
      relations: ['alice', 'old', 'doubt', 'region', 'hidden'].map((target) => ({ source: 'job', target, predicate: 'urn:p' })),
    };
    const kept = [item('job', {}, { status: 'in' })];
    const neighbours = [item('old', {}, { status: 'out' }), item('doubt', {}, { status: 'maybe' }), item('alice', {}, { status: null })];
    const found = temporalNetwork(new Map([...neighbours, ...kept].map((row) => [row.uri, row])), answer, ['urn:Hidden'], bucketOf);
    expect(found.nodes.map((node) => [node.uri, node.standing])).toEqual([
      ['job', 'in'],
      ['alice', 'undated'],
      ['doubt', 'maybe'],
    ]);
    expect(found.relations.map((relation) => relation.target)).toEqual(['alice', 'doubt']);
    expect(found.out).toBe(1);
  });

  it('keeps an individual of several classes under the one its row was kept for', () => {
    const answer = { items: [{ uri: 'job', class_uri: 'urn:Hidden' }], neighbors: [], relations: [] };
    const found = temporalNetwork(new Map([['job', item('job', {}, { status: 'in' })]]), answer, ['urn:Hidden'], bucketOf);
    expect(found.nodes.map((node) => [node.uri, node.class_uri])).toEqual([['job', 'urn:Work']]);
  });
});
