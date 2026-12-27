import { describe, expect, it } from 'vitest';
import { job, run } from './jobs-fixtures.testkit';
import {
  emptyRunsCache,
  frameAnchor,
  frameSpan,
  ganttAxis,
  ganttBar,
  ganttDays,
  markLabel,
  zonedTime,
  ganttRows,
  mergeRuns,
  parseGanttWindow,
  readBackTo,
  runsWithin,
} from './jobs-gantt-model';

const NOW = Date.parse('2026-10-02T12:00:00Z');
const at = (iso: string) => ({ started_at: iso, fired_at: iso });

describe('the Overview timeline', () => {
  it('spans the window, a quarter of it ahead of now, with its marks', () => {
    const axis = ganttAxis(24, NOW);
    expect(axis.start).toBe(NOW - 24 * 3_600_000);
    expect(axis.end).toBe(NOW + 6 * 3_600_000);
    expect(axis.now).toBeCloseTo(80);
    // Marks on full hours only, every 4 h over a day; one moved back a frame, too.
    expect(axis.marks.length).toBeGreaterThanOrEqual(7);
    for (const anchor of [NOW, NOW - 90 * 60_000 - 17_000]) {
      for (const mark of ganttAxis(24, NOW, 6, anchor).marks) {
        expect(new Date(mark.at).getMinutes()).toBe(0);
        expect(new Date(mark.at).getHours() % 4).toBe(0);
      }
    }
    expect([parseGanttWindow('6'), parseGanttWindow('7'), parseGanttWindow(null)]).toEqual(['6', '24', '24']);
  });

  it('places a run by when it started and how long it took, and leaves out one before the window', () => {
    const axis = ganttAxis(1, NOW);
    const bar = ganttBar(run({ ...at('2026-10-02T11:30:00Z'), finished_at: '2026-10-02T11:45:00Z' }), axis, NOW);
    expect(bar?.left).toBeCloseTo(40);
    expect(bar?.width).toBeCloseTo(20);
    expect(ganttBar(run({ ...at('2026-10-02T09:00:00Z'), finished_at: '2026-10-02T09:01:00Z' }), axis, NOW)).toBeNull();
    // A running run reaches now.
    const live = ganttBar(run({ ...at('2026-10-02T11:45:00Z'), finished_at: null, duration_ms: null, status: 'RUNNING' }), axis, NOW);
    expect((live?.left ?? 0) + (live?.width ?? 0)).toBeCloseTo(80);
  });

  it('lists the orchestrations that ran or tick in the window, the latest first; a paused one ticks nowhere', () => {
    const axis = ganttAxis(24, NOW);
    const early = job({ key: 'a/early', name: 'early', next_at: null });
    const late = job({ key: 'a/late', name: 'late', next_at: null });
    const ticking = job({ key: 'a/ticking', name: 'ticking', next_at: '2026-10-02T13:00:00Z' });
    const paused = job({ key: 'a/paused', name: 'paused', next_at: '2026-10-02T13:00:00Z', paused: true });
    const idle = job({ key: 'a/idle', name: 'idle', next_at: null });
    const runs = [
      run({ key: 'a/early:1', module_id: 'a', job: 'early', ...at('2026-10-02T01:00:00Z') }),
      run({ key: 'a/late:1', module_id: 'a', job: 'late', ...at('2026-10-02T10:00:00Z') }),
    ];
    const rows = ganttRows([early, late, ticking, paused, idle], runs, axis, NOW);
    expect(rows.map((r) => r.job.name)).toEqual(['late', 'early', 'ticking']);
    expect(rows[2].next).not.toBeNull();
  });

  it('keeps the runs of the frame, each once', () => {
    const start = NOW - 3_600_000;
    const recent = run({ key: 'a/x:1', ...at('2026-10-02T11:30:00Z'), finished_at: '2026-10-02T11:31:00Z' });
    const old = run({ key: 'a/x:2', ...at('2026-10-01T00:00:00Z'), finished_at: '2026-10-01T00:01:00Z' });
    expect(runsWithin([recent, old, recent], start, NOW).map((r) => r.key)).toEqual(['a/x:1']);
  });

  it('moves the frame back a window at a time, never past now', () => {
    expect(frameAnchor(6, 0, NOW)).toBe(NOW);
    expect(frameAnchor(6, 2, NOW)).toBe(NOW - 12 * 3_600_000);
    expect(frameAnchor(6, -1, NOW)).toBe(NOW);
    expect(frameSpan(4, 1, NOW)).toEqual({ start: NOW - 8 * 3_600_000, end: NOW - 3 * 3_600_000 });
    // A frame moved back leaves now off its axis.
    expect(ganttAxis(1, NOW, 6, frameAnchor(1, 3, NOW)).now).toBeGreaterThan(100);
  });
});

describe('the runs cache', () => {
  const span = { start: NOW - 24 * 3_600_000, end: NOW };
  const done = (key: string, iso: string) => run({ key, ...at(iso), status: 'SUCCEEDED', finished_at: iso });

  it('reads the whole frame first, then only back to the oldest run in progress', () => {
    const cache = emptyRunsCache('');
    expect(readBackTo(cache, span, NOW)).toBe(span.start);
    const pending = run({ key: 'a/x:2', ...at('2026-10-02T10:00:00Z'), status: 'RUNNING', finished_at: null });
    const read = mergeRuns(cache, [done('a/x:1', '2026-10-02T11:00:00Z'), pending], span.start);
    expect(readBackTo(read, span, NOW)).toBe(Date.parse('2026-10-02T10:00:00Z') - 60_000);
    const settled = mergeRuns(read, [{ ...pending, status: 'SUCCEEDED', finished_at: '2026-10-02T10:05:00Z' }], NOW);
    expect(settled.runs.size).toBe(2);
    expect(readBackTo(settled, span, NOW)).toBe(Date.parse('2026-10-02T11:00:00Z') - 60_000);
  });

  it('does not read a past frame it already holds', () => {
    const past = { start: NOW - 48 * 3_600_000, end: NOW - 24 * 3_600_000 };
    const cache = mergeRuns(emptyRunsCache(''), [done('a/x:1', '2026-10-01T00:00:00Z')], past.start);
    expect(readBackTo(cache, past, NOW)).toBeNull();
    expect(readBackTo(cache, { start: past.start - 3_600_000, end: past.end }, NOW)).toBe(past.start - 3_600_000);
  });
});

describe('the days above the hours', () => {
  it('splits the axis at local midnights, each day clipped to it', () => {
    const axis = ganttAxis(48, NOW);
    const days = ganttDays(axis);
    expect(days.length).toBeGreaterThanOrEqual(3);
    expect(days[0].left).toBe(0);
    const total = days.reduce((sum, d) => sum + d.width, 0);
    expect(total).toBeCloseTo(100);
    for (const day of days.slice(1)) {
      expect(new Date(day.at).getHours()).toBe(0);
      expect(new Date(day.at).getMinutes()).toBe(0);
    }
  });
});

describe("the organization's timezone", () => {
  it('marks the full hours and the midnights of that timezone', () => {
    // Asia/Kolkata is UTC+5:30: its full hours fall on the half hours of UTC.
    const axis = ganttAxis(24, NOW, 6, NOW, 'Asia/Kolkata');
    expect(axis.marks.length).toBeGreaterThan(0);
    for (const mark of axis.marks) {
      expect(zonedTime(mark.at, 'Asia/Kolkata')).toMatchObject({ minute: 0 });
      expect(zonedTime(mark.at, 'Asia/Kolkata').hour % 4).toBe(0);
      expect(new Date(mark.at).getUTCMinutes()).toBe(30);
    }
    const days = ganttDays(ganttAxis(48, NOW, 6, NOW, 'Asia/Kolkata'), 'Asia/Kolkata');
    for (const day of days.slice(1)) expect(zonedTime(day.at, 'Asia/Kolkata')).toEqual({ hour: 0, minute: 0 });
    expect(markLabel(Date.parse('2026-10-02T06:30:00Z'), 24, 'Asia/Kolkata')).toBe('12:00');
  });
});
