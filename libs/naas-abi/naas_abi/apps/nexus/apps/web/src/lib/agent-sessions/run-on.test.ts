// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { emptyView, reduceEvents } from './reducer';
import { placementOf, placementText } from './run-on';
import type { SessionEvent } from './types';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

function status(seq: number, data: Record<string, unknown>): SessionEvent {
  return { session_id: 's1', seq, at: '2026-12-09T00:00:00Z', kind: 'status', turn_id: null, data };
}

describe('the placement of a session on a machine', () => {
  it('reads the first starting status of a machine', () => {
    expect(placementOf(status(1, { state: 'starting', detail: 'starting' }))).toBeNull();
    expect(placementOf(status(1, { state: 'idle', machine_id: 'm-1', direct: false }))).toBeNull();
    expect(
      placementOf(
        status(1, {
          state: 'starting',
          machine_id: 'm-1',
          direct: false,
          detail: 'runs jailed',
          direct_refused: ['organisation', 'machine'],
        }),
      ),
    ).toEqual({ machineId: 'm-1', direct: false, detail: 'runs jailed', directRefused: ['organisation', 'machine'] });
  });

  it('says where it runs, and why a direct start runs in a sandbox', () => {
    const base = { machineId: 'm-1', detail: null };
    expect(placementText({ ...base, direct: true, directRefused: [] })).toBe('Runs directly as you on an enrolled machine, with no sandbox.');
    expect(placementText({ ...base, direct: false, directRefused: [] }, 'laptop')).toBe('Runs in a sandbox on the machine laptop.');
    expect(placementText({ ...base, direct: false, directRefused: ['organisation'] })).toBe(
      'Runs in a sandbox on an enrolled machine: direct mode was asked, and your organization does not allow direct mode.',
    );
    expect(placementText({ ...base, direct: false, directRefused: ['organisation', 'machine'] })).toContain(
      "your organization does not allow direct mode; the machine’s node does not allow it (abi-node up --allow-direct)",
    );
  });

  it('keeps the first start: a later status of a resume does not change it', () => {
    const view = reduceEvents(emptyView(), [
      status(1, { state: 'starting', machine_id: 'm-1', direct: false, direct_refused: ['machine'] }),
      status(2, { state: 'idle' }),
      status(3, { state: 'starting', machine_id: 'm-1', direct: false }),
    ]);
    expect(view.placement).toEqual({ machineId: 'm-1', direct: false, detail: null, directRefused: ['machine'] });
    expect(reduceEvents(emptyView(), [status(1, { state: 'starting', detail: 'starting' })]).placement).toBeNull();
  });
});
