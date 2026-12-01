import { describe, expect, it } from 'vitest';
import { job, run } from './jobs-fixtures';
import { ganttAxis, ganttBar, ganttRows, parseGanttWindow, runsSince } from './jobs-gantt-model';

const NOW = Date.parse('2026-10-02T12:00:00Z');
const at = (iso: string) => ({ started_at: iso, fired_at: iso });

describe('the Overview timeline', () => {
  it('spans the window, a quarter of it ahead of now, with its marks', () => {
    const axis = ganttAxis(24, NOW);
    expect(axis.start).toBe(NOW - 24 * 3_600_000);
    expect(axis.end).toBe(NOW + 6 * 3_600_000);
    expect(axis.now).toBeCloseTo(80);
    expect(axis.marks).toHaveLength(6);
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

  it('keeps the runs of the window, read from the newest', () => {
    const since = NOW - 3_600_000;
    const kept = runsSince([run(at('2026-10-02T11:30:00Z')), run(at('2026-10-01T00:00:00Z'))], since);
    expect(kept).toHaveLength(1);
  });
});
