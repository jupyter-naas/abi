// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Result } from '@/app/settings/system/data/data-api';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import type { ActivityApi } from '@/components/activity/activity-api';
import type { LiveStream } from '@/components/activity/activity-live';
import type { EventSummary, EventTypeRow } from '@/components/activity/activity-types';
import { mount, type Mounted } from '@/lib/testing/mount';
import { AccessHeaderSlotContext } from '../access-list';
import { allowAll, fakeApi as fakeIamApi } from '../service-fixtures';
import { AuditView } from './audit';

let search = '';
const replace = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace, push: vi.fn() }),
  usePathname: () => '/settings/access/audit',
  useSearchParams: () => new URLSearchParams(search),
}));

const ABI = 'http://ontology.naas.ai/abi/';
const POLICY = `${ABI}iam/PolicyAttachmentChange`;
const REVEAL = `${ABI}sysadmin/ResourceReveal`;
const OTHER = `${ABI}AdminChange`;

const TYPES: EventTypeRow[] = [
  { uri: OTHER, label: 'Other change', service: 'platform', count: 1, last_at: null, registered: true },
  { uri: POLICY, label: 'PolicyAttachmentChange', service: 'iam', count: 1, last_at: null, registered: true },
  { uri: REVEAL, label: 'ResourceReveal', service: 'sysadmin', count: 1, last_at: null, registered: true },
];

const change = (seq: number, type: string, fields: Partial<PlatformEvent> = {}): PlatformEvent => ({
  _uri: `${ABI}event/${seq}`,
  _class_uri: type,
  _seq: seq,
  created_at: `2026-12-09T10:0${seq}:00+00:00`,
  actor_id: 'usr_1',
  operation: 'attach_policy',
  target_service: 'iam',
  resource_id: 'builtin.admin/usr_2',
  phase: 'succeeded',
  ...fields,
});

const SUMMARY: EventSummary = {
  since: '2026-12-08T12:00:00+00:00',
  until: '2026-12-09T12:00:00+00:00',
  bucket_seconds: 1800,
  total: 3,
  actors: 1,
  errors: 0,
  truncated: false,
  services: [],
  timeline: [],
  top_actors: [],
  types: [],
  facets: { actors: [{ actor: 'usr_1', name: 'Ada', count: 3 }], workspaces: [] },
};

const ok = <T,>(data: T): Promise<Result<T>> => Promise.resolve({ ok: true, data });
const live: LiveStream = (_query, onFrame, signal) => {
  onFrame({ type: 'status', state: 'live', seq: 3 });
  return new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve()));
};

function activityApi(overrides: Partial<ActivityApi> = {}): ActivityApi {
  return {
    summary: vi.fn(() => ok(SUMMARY)),
    events: vi.fn(() =>
      ok([
        change(3, OTHER, { operation: 'put_set', target_service: 'keyvalue', resource_id: 'set-1' }),
        change(2, REVEAL, { operation: 'reveal', target_service: 'secret', resource_id: 'API_TOKEN' }),
        change(1, POLICY, { phase: 'failed', error_type: 'PermissionDeniedError' }),
      ]),
    ),
    types: vi.fn(() => ok(TYPES)),
    live,
    ...overrides,
  };
}

let mounted: Mounted | null = null;
let slot: HTMLElement;
beforeEach(() => {
  search = '';
  replace.mockClear();
  localStorage.clear();
  slot = document.createElement('div');
  document.body.append(slot);
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  slot.remove();
});

/** Access › Audit as its page shows it: the Access header's slot around it. */
function InAccess({ api }: { api: ActivityApi }) {
  return createElement(
    AccessHeaderSlotContext.Provider,
    { value: slot },
    createElement(AuditView, { api: fakeIamApi({}), can: allowAll, activityApi: api }),
  );
}

async function open(api: ActivityApi) {
  mounted = await mount(InAccess, { api });
  await mounted.flush();
  await mounted.flush();
  return mounted;
}

const headers = () => [...document.querySelectorAll('[data-events] table thead th')].map((th) => th.textContent?.trim() ?? '');
const rows = () => [...document.querySelectorAll('[data-events] table tbody tr')].map((tr) => tr.textContent ?? '');

describe('Access › Audit', () => {
  it("is Activity's Events database alone: no tabs, no header of its own, Live in the Access header", async () => {
    const api = activityApi();
    await open(api);

    expect(document.querySelector('[data-scope="audit"][data-events-only]')).not.toBeNull();
    expect(document.querySelector('[role="tablist"][aria-label="Activity views"]')).toBeNull();
    expect(document.querySelector('h2')).toBeNull();
    expect(slot.querySelector('[data-live]')).not.toBeNull();
    // A database page: no framed card around the view bar and the table.
    expect(document.querySelector('[data-events]')?.className).toBe('activity-events-db');
    expect(api.types).toHaveBeenCalled();
    expect(vi.mocked(api.events).mock.calls[0][0]).toMatchObject({ q: '' });
  });

  it("starts on an audit's table, newest first: time, type, actor, service, changed service, operation, resource, outcome", async () => {
    await open(activityApi());

    expect(document.querySelector('[data-events]')?.textContent).toContain('Changes');
    expect(headers().filter(Boolean)).toEqual(['Type', 'Time', 'Actor', 'Service', 'Changed service', 'Operation', 'Resource', 'Outcome']);
    const shown = rows();
    expect(shown[0]).toContain('Other change');
    expect(shown[0]).toContain('put_set');
    expect(shown[1]).toContain('ResourceReveal');
    expect(shown[1]).toContain('API_TOKEN');
    expect(shown[2]).toContain('failed (PermissionDeniedError)');
    expect(document.querySelector('[data-events]')?.textContent).toContain('3 changes');
  });

  it("offers only the audit's types to filter on, and keeps its views apart from Activity's", async () => {
    await open(activityApi());

    await mounted!.click(document.querySelector('[data-events] [aria-label="Filter"]'));
    const add = [...document.querySelectorAll('button')].find((b) => b.textContent?.includes('Add filter'));
    await mounted!.click(add ?? null);
    await mounted!.select(document.querySelector('select'), 'type');
    const value = document.querySelectorAll('select')[2] as HTMLSelectElement;
    expect([...value.options].map((o) => o.textContent)).toEqual([
      'Select a value…',
      'Other change',
      'PolicyAttachmentChange',
      'ResourceReveal',
    ]);

    expect(localStorage.getItem('nexus.activity.events.views.v1.audit')).not.toBeNull();
    expect(localStorage.getItem('nexus.activity.events.views.v1.platform')).toBeNull();
  });

  it('keeps its filters and the change opened in its own address, which says no tab', async () => {
    await open(activityApi());

    const first = document.querySelector('[data-events] [data-event]');
    await mounted!.click(first?.closest('tr') ?? first);
    expect(String(replace.mock.calls.at(-1)?.[0])).toBe(`/settings/access/audit?event=${encodeURIComponent(`${ABI}event/3`)}`);
  });

  it('says so, with the kit, when the audit is not theirs to read', async () => {
    await open(activityApi({ types: vi.fn(() => Promise.resolve({ ok: false as const, status: 403, reason: 'Forbidden' })) }));

    expect(document.body.textContent).toContain('The audit is not yours to read');
  });
});
