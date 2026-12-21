import { describe, expect, it } from 'vitest';
import { run } from './jobs-fixtures.testkit';
import { frameFigures, lastRuns } from './jobs-overview';

describe('the Overview', () => {
  it("counts the frame's successes and failures, and their rate", () => {
    const runs = [
      run({ key: 'a', status: 'SUCCEEDED' }),
      run({ key: 'b', status: 'SUCCEEDED' }),
      run({ key: 'c', status: 'FAILED' }),
      run({ key: 'd', status: 'TIMED_OUT' }),
      run({ key: 'e', status: 'RUNNING' }),
    ];
    expect(frameFigures(runs)).toMatchObject({ succeeded: 2, failed: 2, rate: 0.5 });
    expect(frameFigures([run({ status: 'CANCELLED' })])).toMatchObject({ succeeded: 0, failed: 0, rate: null });
  });

  it('adds up the time the runs took, with the median and the longest', () => {
    const timed = [4_000, 1_000, 10_000, 2_000].map((ms, i) => run({ key: `t${i}`, duration_ms: ms }));
    expect(frameFigures(timed)).toMatchObject({ runTime: 17_000, median: 3_000, longest: 10_000 });
    const untimed = run({ key: 'u', duration_ms: null, started_at: null, finished_at: null, status: 'QUEUED' });
    expect(frameFigures([untimed])).toMatchObject({ runTime: 0, median: null, longest: null });
  });

  it('lists the last runs, newest first', () => {
    const runs = [1, 5, 3, 2, 6, 4].map((h) =>
      run({ key: `r${h}`, started_at: `2026-10-02T0${h}:00:00+00:00`, fired_at: `2026-10-02T0${h}:00:00+00:00` }),
    );
    expect(lastRuns(runs).map((r) => r.key)).toEqual(['r6', 'r5', 'r4', 'r3', 'r2']);
  });
});
