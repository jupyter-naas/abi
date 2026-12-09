// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AuditEntry } from '@/lib/iam-admin/types';
import { mount, type Mounted } from '@/lib/testing/mount';
import { allowAll, fakeApi } from '../service-fixtures';
import { AuditView, filterByOperation, outcome, typeLabel, typeName } from './audit';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

const entry = (over: Partial<AuditEntry> = {}): AuditEntry => ({
  at: '2026-10-19T10:00:00Z',
  actor_id: 'usr_1',
  actor: 'Ada',
  service: 'iam',
  operation: 'attach_policy',
  resource_id: 'builtin.admin/usr_2',
  detail: 'at abi:nexus:organization/acme',
  phase: 'succeeded',
  error: '',
  type: 'http://ontology.naas.ai/abi/iam/PolicyAttachmentChange',
  ...over,
});

describe('audit', () => {
  it('words the outcome, with the error type of a failure', () => {
    expect(outcome(entry())).toBe('succeeded');
    expect(outcome(entry({ phase: 'requested' }))).toBe('requested');
    expect(outcome(entry({ phase: 'failed', error: 'PermissionDeniedError' }))).toBe(
      'failed (PermissionDeniedError)',
    );
  });

  it('filters by operation text', () => {
    const all = [entry(), entry({ operation: 'create_key' })];
    expect(filterByOperation(all, 'KEY').map((e) => e.operation)).toEqual(['create_key']);
    expect(filterByOperation(all, '  ')).toHaveLength(2);
  });

  it('names a type by the last segment of its IRI', () => {
    expect(typeName('http://ontology.naas.ai/abi/iam/PolicyAttachmentChange')).toBe('PolicyAttachmentChange');
    expect(typeName(undefined)).toBe('');
  });

  it('names a type as the API does, else by its IRI', () => {
    const other = 'http://ontology.naas.ai/abi/AdminChange';
    expect(typeLabel(other, [{ uri: other, label: 'Other change' }])).toBe('Other change');
    expect(typeLabel(other, [])).toBe('AdminChange');
  });

  it('shows the IAM changes, the System app\'s and the other changes, and asks the API for one type', async () => {
    const abi = 'http://ontology.naas.ai/abi/';
    const types = [
      { uri: `${abi}iam/PolicyChange`, label: 'PolicyChange' },
      { uri: `${abi}iam/PolicyAttachmentChange`, label: 'PolicyAttachmentChange' },
      { uri: `${abi}sysadmin/ResourceChange`, label: 'ResourceChange' },
      { uri: `${abi}sysadmin/ResourceReveal`, label: 'ResourceReveal' },
      { uri: `${abi}sysadmin/JobChange`, label: 'JobChange' },
      { uri: `${abi}sysadmin/AgentRunChange`, label: 'AgentRunChange' },
      { uri: `${abi}AdminChange`, label: 'Other change' },
    ];
    const items = [
      entry(),
      entry({ service: 'secret', operation: 'reveal', resource_id: 'OPENAI_API_KEY', type: `${abi}sysadmin/ResourceReveal` }),
      entry({ operation: 'put_set', resource_id: 'set-1', type: `${abi}AdminChange` }),
    ];
    const audit = vi.fn((_filter: { type?: string }) => Promise.resolve({ items, types }));
    mounted = await mount(AuditView, { api: fakeApi({ audit }), can: allowAll });
    await mounted.flush();
    const rows = [...document.querySelectorAll('tbody tr')].map((r) => r.textContent ?? '');
    expect(rows[0]).toContain('PolicyAttachmentChange');
    expect(rows[1]).toContain('ResourceReveal');
    expect(rows[1]).toContain('secret');
    expect(rows[2]).toContain('Other change');
    const select = document.querySelector('[aria-label="Type"]') as HTMLSelectElement;
    expect([...select.options].map((o) => o.textContent)).toEqual([
      'Every type of change',
      'PolicyChange',
      'PolicyAttachmentChange',
      'ResourceChange',
      'ResourceReveal',
      'JobChange',
      'AgentRunChange',
      'Other change',
    ]);
    await mounted.select(select, `${abi}sysadmin/JobChange`);
    expect(audit).toHaveBeenLastCalledWith(expect.objectContaining({ type: `${abi}sysadmin/JobChange` }));
    await mounted.select(select, `${abi}AdminChange`);
    expect(audit).toHaveBeenLastCalledWith(expect.objectContaining({ type: `${abi}AdminChange` }));
  });

  it('shows the history and filters it', async () => {
    const audit = vi.fn(() =>
      Promise.resolve({ items: [entry(), entry({ operation: 'create_key', resource_id: 'sa_1/k1', detail: '' })] }),
    );
    mounted = await mount(AuditView, { api: fakeApi({ audit }), can: allowAll });
    await mounted.flush();
    expect(document.querySelectorAll('tbody tr')).toHaveLength(2);
    await mounted.type(document.querySelector('[aria-label="Operation"]'), 'create_key');
    expect(document.querySelectorAll('tbody tr')).toHaveLength(1);
    expect(document.body.textContent).toContain('sa_1/k1');
  });
});
