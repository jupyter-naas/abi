// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { errorFromBody } from './api';
import {
  createSandboxPolicyApi,
  decisionLabel,
  draftChanged,
  draftOf,
  draftWithNewEntries,
  inactiveReasonLabel,
  parseBinaries,
  parseHostPort,
  patternLabel,
  saveErrorMessage,
  savedSummary,
  type SandboxPolicy,
} from './sandbox-policy';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const POLICY: SandboxPolicy = {
  container: 'abi:nexus:organization/o1/nexus:workspace/w1',
  level: 'workspace',
  allowed: [{ host: 'api.example.com', port: 443, binaries: [], protocol: 'rest', access: 'read-write', note: '' }],
  blocked: [],
  may_allow: [],
  access_requests: true,
  direct_on_machines: false,
  version: 3,
  updated_by: null,
  updated_at: null,
};

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('the sandbox policy calls', () => {
  it('name the container in the path, never in the body', async () => {
    const fetchFn = vi.fn(async () => json(200, { policy: POLICY, sandboxes: { updated: 1, failed: 0, pending: 0 } }));
    const api = createSandboxPolicyApi(fetchFn);
    await api.saveWorkspace('w 1', { allowed: [], blocked: [], if_version: 3 });
    const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/agent-sessions/sandbox-policy/workspaces/w%201');
    expect(init.method).toBe('PUT');
    expect(JSON.parse(String(init.body))).toEqual({ allowed: [], blocked: [], if_version: 3 });
    await api.organization('o1');
    expect(fetchFn.mock.calls[1][0]).toBe('/api/agent-sessions/sandbox-policy/organizations/o1');
  });

  it('answer an access request in the workspace the page names', async () => {
    const fetchFn = vi.fn(async () => json(200, {}));
    const api = createSandboxPolicyApi(fetchFn);
    await api.answer('w1', 'ar_1', { session_id: 's1', decision: 'approve', scope: 'workspace' });
    const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/agent-sessions/access-requests/ar_1/answer?workspace_id=w1');
    expect(JSON.parse(String(init.body))).toEqual({ session_id: 's1', decision: 'approve', scope: 'workspace' });
    await api.accessRequests('w1', { state: 'pending', limit: 10 });
    expect(fetchFn.mock.calls[1][0]).toBe('/api/agent-sessions/access-requests?workspace_id=w1&state=pending&limit=10');
  });

  it('give a refusal its kind and message', async () => {
    const api = createSandboxPolicyApi(async () =>
      json(422, { detail: { code: 'INVALID_REQUEST', message: "evil.test:443 is outside the organization's boundary" } }),
    );
    await expect(api.saveWorkspace('w1', { allowed: [], blocked: [], if_version: 0 })).rejects.toMatchObject({
      kind: 'invalid',
      code: 'INVALID_REQUEST',
    });
  });
});

describe('a host as a person types it', () => {
  it('takes a host, a wildcard and a port', () => {
    expect(parseHostPort(' API.Example.com ')).toEqual({ host: 'api.example.com', port: null });
    expect(parseHostPort('*.example.com')).toEqual({ host: '*.example.com', port: null });
    expect(parseHostPort('pypi.org:8443')).toEqual({ host: 'pypi.org', port: 8443 });
  });

  it('refuses a URL, a bad port and nothing', () => {
    expect(parseHostPort('')).toHaveProperty('error');
    expect(parseHostPort('https://example.com')).toHaveProperty('error');
    expect(parseHostPort('example.com:0')).toHaveProperty('error');
    expect(parseHostPort('example.com:http')).toHaveProperty('error');
    expect(parseHostPort(':443')).toHaveProperty('error');
  });

  it('takes absolute paths of processes', () => {
    expect(parseBinaries('/usr/bin/curl, /usr/bin/git')).toEqual(['/usr/bin/curl', '/usr/bin/git']);
    expect(parseBinaries('')).toEqual([]);
    expect(parseBinaries('curl')).toHaveProperty('error');
  });

  it('says a pattern with no port is for every port', () => {
    expect(patternLabel({ host: '*.example.com', port: null })).toBe('*.example.com (every port)');
    expect(patternLabel({ host: 'pypi.org', port: 443 })).toBe('pypi.org:443');
  });
});

describe('a page draft', () => {
  it('knows when it changed', () => {
    const draft = draftOf(POLICY);
    expect(draftChanged(draft, POLICY)).toBe(false);
    expect(draftChanged({ ...draft, blocked: [{ host: 'x.example.com', port: null }] }, POLICY)).toBe(true);
  });

  it('keeps an approval for another process on a host and port that the list has', () => {
    // The workspace allows api.example.com:443 for python; the admin has unsaved edits.
    const python = { ...POLICY.allowed[0], binaries: ['/usr/bin/python3'] };
    const before = { ...POLICY, allowed: [python] };
    const draft = { ...draftOf(before), blocked: [{ host: 'x.example.com', port: null }] };
    // "Allow in this workspace" for curl on the same host and port.
    const curl = { ...python, binaries: ['/usr/bin/curl'], note: 'Allowed from an access request by /usr/bin/curl on 2026-12-08' };
    const after = { ...before, allowed: [python, curl], version: 4 };
    const merged = draftWithNewEntries(draft, before, after);
    expect(merged.allowed).toEqual([python, curl]);
    expect(merged.blocked).toEqual(draft.blocked);
    // Read again with no new entry: the draft stays as it is.
    expect(draftWithNewEntries(merged, after, after)).toBe(merged);
    // An entry the draft has already (the same fields, binaries in another order): not twice.
    const both = { ...python, binaries: ['/usr/bin/python3', '/usr/bin/curl'] };
    const withBoth = { ...draft, allowed: [{ ...both, binaries: ['/usr/bin/curl', '/usr/bin/python3'] }] };
    expect(draftWithNewEntries(withBoth, before, { ...before, allowed: [python, both] }).allowed).toHaveLength(1);
  });

  it('says why a save was refused', () => {
    expect(saveErrorMessage(errorFromBody(409, { detail: { code: 'SANDBOX_POLICY_CONFLICT', message: 'x' } }))).toContain(
      'changed since you opened it',
    );
    expect(
      saveErrorMessage(errorFromBody(422, { detail: { code: 'INVALID_REQUEST', message: 'a.test:443 is blocked by the organization' } })),
    ).toBe('a.test:443 is blocked by the organization');
    expect(saveErrorMessage(errorFromBody(403, { detail: { code: 'FORBIDDEN', message: 'no' } }))).toBe(
      'You may not change this policy.',
    );
  });

  it('counts the running sandboxes a save updated', () => {
    expect(savedSummary({ updated: 0, failed: 0, pending: 0 })).toBe('Saved.');
    expect(savedSummary({ updated: 1, failed: 1, pending: 2 })).toBe(
      'Saved: 1 running sandbox updated, 2 still updating, 1 not updated yet (ABI tries again).',
    );
  });

  it('says each decision', () => {
    expect(decisionLabel({ state: 'approved', scope: 'sandbox' })).toBe('Allowed in this sandbox');
    expect(decisionLabel({ state: 'approved', scope: 'workspace' })).toBe('Allowed in this workspace');
    expect(decisionLabel({ state: 'rejected', scope: null })).toBe('Rejected');
    expect(decisionLabel({ state: 'refused', scope: null })).toBe('Refused by the policy');
  });
});

describe('why an entry is inactive', () => {
  it('says it in words, the host that the sandbox runs on too', () => {
    expect(inactiveReasonLabel('blocked')).toBe('Blocked');
    expect(inactiveReasonLabel('outside_boundary')).toBe('Outside the boundary');
    expect(inactiveReasonLabel('host')).toBe("The sandbox’s host");
    expect(inactiveReasonLabel('other')).toBe('other');
  });
});
