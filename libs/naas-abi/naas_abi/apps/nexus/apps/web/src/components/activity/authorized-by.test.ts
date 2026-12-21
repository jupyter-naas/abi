// @vitest-environment jsdom
import { testTranslator } from '@/i18n/testing';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Result } from '@/app/settings/system/data/data-api';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { mount, type Mounted } from '@/lib/testing/mount';
import { AuthorizedBy } from './authorized-by';
import {
  authorizationQuery,
  decisionText,
  ownAuthorization,
  policyHref,
  recordSimulatorHref,
  statementText,
  type AuthorizationRecord,
  type EventAuthorization,
} from './event-authorization';
import { createActivityApi } from './activity-api';

vi.mock('next/link', async () => {
  const { createElement } = await import('react');
  return {
    default: ({ href, children, ...rest }: { href: string; children: unknown }) =>
      createElement('a', { href, ...rest }, children as never),
  };
});

const ABI = 'http://ontology.naas.ai/abi/';
const KV = `${ABI}keyvalue/KeyValueSet`;

const kvEvent = (fields: Partial<PlatformEvent> = {}): PlatformEvent => ({
  _uri: `${ABI}event/9`,
  _class_uri: KV,
  _seq: 9,
  _stored_at: '2026-12-09T10:00:01+00:00',
  created_at: '2026-12-09T10:00:00+00:00',
  actor_id: 'usr_a',
  trace_id: 't1',
  span_id: 's1',
  ...fields,
});

const RECORD: AuthorizationRecord = {
  uri: `${ABI}event/8`,
  type: `${ABI}ActionPerformed`,
  decision: 'allowed',
  action: 'keyvalue:Set',
  resource: 'abi:nexus:organization/o1/keyvalue:key/a',
  outcome: 'performed',
  reason: 'allow',
  policy_id: 'pol_kv',
  statement_index: 2,
  statement_sid: 'KvWrite',
  decided_by: 'user',
  principal_id: 'usr_a',
  match: 'action',
};

const answer = (records: AuthorizationRecord[], realizes = ['keyvalue:Set']): Result<EventAuthorization> => ({
  ok: true,
  data: { trace_id: 't1', realizes, records, available: true },
});

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

async function show(event: PlatformEvent, authorization?: ReturnType<typeof vi.fn>, onOpenEvent = vi.fn()) {
  mounted = await mount(AuthorizedBy, { event, api: { authorization }, onOpenEvent });
  await mounted.flush();
  return mounted;
}

const link = (m: Mounted, name: string) => m.host.querySelector(`a[data-link="${name}"]`)?.getAttribute('href');

describe('Activity › an event › Authorized by', () => {
  it("names the action, the decision and the policy of the call's record, with its links", async () => {
    const authorization = vi.fn().mockResolvedValue(
      answer([RECORD, { ...RECORD, uri: `${ABI}event/7`, action: 'nexus:PutSecret', match: 'trace' }]),
    );
    const onOpenEvent = vi.fn();
    const m = await show(kvEvent(), authorization, onOpenEvent);

    expect(authorization).toHaveBeenCalledWith({ trace_id: 't1', span_id: 's1', event_type: KV, at: '2026-12-09T10:00:00+00:00' });
    const block = m.host.querySelector('[data-authorized-by]')!;
    expect(block.querySelector('h4')?.textContent).toBe('Authorized by');
    expect(block.textContent).toContain('keyvalue:Set');
    expect(block.querySelector('[data-decision]')?.textContent).toBe('Allowed');
    expect(block.textContent).toContain('statement KvWrite');
    expect(link(m, 'policy')).toBe('/settings/access/policies/pol_kv');
    expect(link(m, 'simulator')).toBe(
      `/settings/access/simulator?principal=usr_a&action=keyvalue%3ASet&resource=${encodeURIComponent(RECORD.resource!)}`,
    );
    expect(block.querySelector('[data-authorized-others="1"]')?.textContent).toContain('nexus:PutSecret');

    await m.click(m.host.querySelector('[data-link="record"]'));
    expect(onOpenEvent).toHaveBeenCalledWith(`${ABI}event/8`);
  });

  it('says plainly when IAM recorded nothing for the call, and offers the Simulator on the action', async () => {
    const m = await show(kvEvent(), vi.fn().mockResolvedValue(answer([])));

    const none = m.host.querySelector('[data-authorized-none="no-record"]')!;
    expect(none.textContent).toContain('No authorization record for this event');
    expect(none.textContent).toContain('an allowed read');
    expect(link(m, 'simulator')).toBe('/settings/access/simulator?principal=usr_a&action=keyvalue%3ASet');
    expect(link(m, 'policy')).toBeUndefined();
  });

  it('heads a record of the same call that is not its action as such', async () => {
    const m = await show(kvEvent(), vi.fn().mockResolvedValue(answer([{ ...RECORD, action: 'nexus:Other', match: 'trace' }])));
    expect(m.host.querySelector('[data-authorized-by] h4')?.textContent).toBe('In the same call');
  });

  it('says an event without a trace cannot be joined, and asks nothing', async () => {
    const authorization = vi.fn();
    const m = await show(kvEvent({ trace_id: undefined }), authorization);
    expect(authorization).not.toHaveBeenCalled();
    expect(m.host.querySelector('[data-authorized-none="no-trace"]')?.textContent).toContain('names no trace');
  });

  it('says why when the log cannot be read', async () => {
    const m = await show(kvEvent(), vi.fn().mockResolvedValue({ ok: false, status: 503, reason: 'The event log cannot be read' }));
    expect(m.host.querySelector('[data-authorized-none="failed"]')?.textContent).toContain('The event log cannot be read');
  });

  it("reads an action record's own fields, a denial as denied, without asking", async () => {
    const authorization = vi.fn();
    const denial = kvEvent({
      _class_uri: `${ABI}ActionDenied`,
      action_name: 'secret:Get',
      outcome: 'denied',
      decision_reason: 'explicit_deny',
      policy_id: 'pol_no',
      statement_index: 0,
      principal_id: 'usr_b',
      resource_name: 'abi:secret:secret/x',
    });
    const m = await show(denial, authorization);
    expect(authorization).not.toHaveBeenCalled();
    expect(m.host.querySelector('[data-authorized-by] h4')?.textContent).toBe('Authorization');
    expect(m.host.querySelector('[data-decision]')?.textContent).toBe('Denied');
    expect(m.host.textContent).toContain('statement #0');
    expect(link(m, 'policy')).toBe('/settings/access/policies/pol_no');
    expect(link(m, 'simulator')).toBe('/settings/access/simulator?principal=usr_b&action=secret%3AGet&resource=abi%3Asecret%3Asecret%2Fx');
    // The record is the event open: no link to open it again.
    expect(m.host.querySelector('[data-link="record"]')).toBeNull();
  });

  it('shows nothing for an event when the page reads no authorization', async () => {
    const m = await show(kvEvent(), undefined);
    expect(m.host.querySelector('[data-authorized-by]')).toBeNull();
  });
});

describe('the authorization model', () => {
  it('asks by trace, span, type and time, and not for an action record', () => {
    expect(authorizationQuery(kvEvent({ span_id: undefined }))).toEqual({ trace_id: 't1', span_id: null, event_type: KV, at: '2026-12-09T10:00:00+00:00' });
    expect(authorizationQuery(kvEvent({ _class_uri: `${ABI}ActionPerformed`, action_name: 'keyvalue:Set' }))).toBeNull();
    expect(ownAuthorization(kvEvent())).toBeNull();
  });

  it('words the decision and the statement', () => {
    expect(testTranslator('en')(decisionText({ decision: 'denied', outcome: 'not_found' }).key as never)).toBe('Denied (hidden as not found)');
    expect(statementText({ statement_sid: null, statement_index: 3 })).toBe('#3');
    expect(statementText({ statement_sid: null, statement_index: null })).toBeNull();
    expect(policyHref('pol 1')).toBe('/settings/access/policies/pol%201');
    expect(recordSimulatorHref({ principal_id: null, actor_id: 'sa_1', action: 'x:Y', resource: null })).toBe(
      '/settings/access/simulator?principal=sa_1&action=x%3AY',
    );
  });

  it("reads the scope's own route", async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ trace_id: 't', realizes: [], records: [], available: true })));
    await createActivityApi('admin', fetcher).authorization!({ trace_id: 't1', event_type: KV, span_id: null, at: null });
    expect(fetcher).toHaveBeenCalledWith(`/api/admin/audit/events/authorization?trace_id=t1&event_type=${encodeURIComponent(KV)}`);
    await createActivityApi('platform', fetcher).authorization!({ trace_id: 't1' });
    expect(fetcher).toHaveBeenLastCalledWith('/api/admin/events/authorization?trace_id=t1');
  });
});
