// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AuditEntry } from '@/lib/iam-admin/types';
import { mount, type Mounted } from '@/lib/testing/mount';
import { allowAll, fakeApi } from '../service-fixtures';
import { AuditView, filterByOperation, outcome, typeName } from './audit';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

const entry = (over: Partial<AuditEntry> = {}): AuditEntry => ({
  at: '2026-10-19T10:00:00Z',
  actor_id: 'usr_1',
  actor: 'Ada',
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

  it('shows each change with its type, and asks the API for one type', async () => {
    const types = [
      { uri: 'http://ontology.naas.ai/abi/iam/PolicyChange', label: 'PolicyChange' },
      { uri: 'http://ontology.naas.ai/abi/iam/PolicyAttachmentChange', label: 'PolicyAttachmentChange' },
    ];
    const audit = vi.fn((_filter: { type?: string }) => Promise.resolve({ items: [entry()], types }));
    mounted = await mount(AuditView, { api: fakeApi({ audit }), can: allowAll });
    await mounted.flush();
    expect(document.querySelector('tbody tr')?.textContent).toContain('PolicyAttachmentChange');
    const select = document.querySelector('[aria-label="Type"]') as HTMLSelectElement;
    expect([...select.options].map((o) => o.textContent)).toEqual([
      'Every type of change',
      'PolicyChange',
      'PolicyAttachmentChange',
    ]);
    await mounted.select(select, types[0].uri);
    expect(audit).toHaveBeenLastCalledWith(expect.objectContaining({ type: types[0].uri }));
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
