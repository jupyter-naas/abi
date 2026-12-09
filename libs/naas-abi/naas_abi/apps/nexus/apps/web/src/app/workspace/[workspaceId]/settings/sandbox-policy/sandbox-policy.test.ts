// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { errorFromBody } from '@/lib/agent-sessions/api';
import type {
  AccessRequestRecord,
  EffectivePolicy,
  PolicyRead,
  SandboxPolicy,
  SandboxPolicyApi,
} from '@/lib/agent-sessions/sandbox-policy';

const toast = vi.hoisted(() => vi.fn());
vi.mock('@/components/ui/toast', () => ({ toast }));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
vi.mock('next/navigation', () => ({
  useParams: () => ({ workspaceId: 'w1' }),
  usePathname: () => '/workspace/w1/settings/sandbox-policy',
}));

import { useAuthStore } from '@/stores/auth';
import { WorkspaceSandboxPolicy } from './sandbox-policy';

let mounted: Mounted | null = null;
beforeEach(() => {
  useAuthStore.setState({ user: { id: 'ada', email: 'ada@example.invalid', name: 'Ada', createdAt: new Date() } });
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const POLICY: SandboxPolicy = {
  container: 'abi:nexus:organization/o1/nexus:workspace/w1',
  level: 'workspace',
  allowed: [{ host: 'api.example.com', port: 443, binaries: [], protocol: 'rest', access: 'read-write', note: 'The build' }],
  blocked: [],
  may_allow: [],
  access_requests: true,
  direct_on_machines: false,
  version: 1,
  updated_by: null,
  updated_at: null,
};

const FLOOR: SandboxPolicy = {
  ...POLICY,
  container: 'abi:nexus:organization/o1',
  level: 'organization',
  allowed: [],
  blocked: [{ host: 'evil.example.com', port: null }],
  may_allow: [{ host: '*.example.com', port: null }],
};

const EFFECTIVE: EffectivePolicy = {
  container: POLICY.container,
  hash: 'h',
  rules: [],
  inactive: [
    {
      rule: {
        name: 'abi_ws_1',
        host: 'old.evil.example.com',
        port: 443,
        binaries: ['/**'],
        protocol: 'rest',
        access: 'read-write',
        source: 'workspace',
        note: '',
      },
      reason: 'blocked',
      detail: 'Blocked by the organization (*.evil.example.com)',
    },
  ],
};

function request(over: Partial<AccessRequestRecord> = {}): AccessRequestRecord {
  return {
    id: 'ar_1',
    session_id: 's1',
    sandbox_id: 'sb-1',
    container: POLICY.container,
    organization: 'o1',
    workspace: 'w1',
    project: null,
    host: 'files.example.com',
    port: 443,
    binary: '/usr/bin/curl',
    protocol: 'rest',
    access: 'read-write',
    rule: { protocol: 'rest', access: 'read-write' },
    state: 'pending',
    reason: null,
    decided_by: null,
    scope: null,
    owner: 'alice',
    created_at: '2026-12-07T10:00:00Z',
    updated_at: '2026-12-07T10:00:00Z',
    decided_at: null,
    ...over,
  };
}

const ANSWERED = request({ id: 'ar_0', host: 'pypi.org', state: 'rejected', decided_by: 'user:ada', decided_at: '2026-12-07T09:00:00Z' });

function fakeApi(read: PolicyRead, over: Partial<SandboxPolicyApi> = {}): SandboxPolicyApi {
  let pending = [request()];
  return {
    workspace: vi.fn(async () => read),
    effective: vi.fn(async () => EFFECTIVE),
    organization: vi.fn(async () => ({ policy: FLOOR, rights: { update: false, approve: false } })),
    saveWorkspace: vi.fn(async (_ws: string, input: { allowed: unknown; blocked: unknown }) => ({
      policy: { ...read.policy, ...(input as object), version: read.policy.version + 1 },
      sandboxes: { updated: 1, failed: 0, pending: 0 },
    })),
    // Each state on its own, as the page reads them.
    accessRequests: vi.fn(async (_ws: string, params: { state?: string }) => ({
      items: params.state === 'pending' ? pending : params.state === ANSWERED.state ? [ANSWERED] : [],
      cursor: null,
    })),
    answer: vi.fn(async (_ws: string, id: string, input: { decision: string; scope?: string }) => {
      pending = pending.filter((r) => r.id !== id);
      return request({ id, state: input.decision === 'approve' ? 'approved' : 'rejected', scope: (input.scope ?? null) as never });
    }),
    ...over,
  } as unknown as SandboxPolicyApi;
}

const ADMIN: PolicyRead = { policy: POLICY, rights: { update: true, approve: true } };
const part = (m: Mounted, testId: string) => m.host.querySelector(`[data-testid="${testId}"]`) as HTMLElement | null;
const buttonNamed = (root: Element, name: string) =>
  [...root.querySelectorAll('button')].find((b) => b.textContent?.trim() === name) ?? null;

describe('Workspace settings › Sandbox policy', () => {
  it("shows the workspace's hosts, the organization's rules and the inactive entries", async () => {
    const api = fakeApi(ADMIN);
    mounted = await mount(WorkspaceSandboxPolicy, { workspaceId: 'w1', organizationId: 'o1', api });
    await mounted.flush();
    expect(part(mounted, 'sandbox-policy-allowed')?.textContent).toContain('api.example.com:443');
    expect(part(mounted, 'sandbox-policy-allowed')?.textContent).toContain('The build');
    const floor = part(mounted, 'sandbox-policy-floor');
    expect(floor?.textContent).toContain('evil.example.com (every port)');
    expect(floor?.textContent).toContain('*.example.com (every port)');
    // The organization's rules are read only.
    expect(floor?.querySelector('button, form')).toBeNull();
    const inactive = part(mounted, 'sandbox-policy-inactive');
    expect(inactive?.textContent).toContain('old.evil.example.com:443');
    expect(inactive?.textContent).toContain('Blocked');
    expect(inactive?.textContent).toContain('Blocked by the organization (*.evil.example.com)');
  });

  it('adds an allowed host, and shows why the service refuses one', async () => {
    const api = fakeApi(ADMIN, {
      saveWorkspace: vi.fn(async () => {
        throw errorFromBody(422, {
          detail: {
            code: 'INVALID_REQUEST',
            message: "other.test:443 is outside the organization's boundary (may_allow: *.example.com)",
          },
        });
      }),
    });
    mounted = await mount(WorkspaceSandboxPolicy, { workspaceId: 'w1', organizationId: 'o1', api });
    await mounted.flush();
    const allowed = part(mounted, 'sandbox-policy-allowed')!;
    await mounted.type(allowed.querySelector('input'), 'other.test');
    await mounted.click(allowed.querySelector('button[type="submit"]'));
    await mounted.click(part(mounted, 'sandbox-policy-save'));
    await mounted.flush();
    expect(api.saveWorkspace).toHaveBeenCalledWith('w1', {
      allowed: [
        POLICY.allowed[0],
        { host: 'other.test', port: 443, binaries: [], protocol: 'rest', access: 'read-write', note: '' },
      ],
      blocked: [],
      if_version: 1,
    });
    expect(mounted.host.querySelector('[role="alert"]')?.textContent).toContain("outside the organization's boundary");
  });

  it('answers a pending request, and lists the recent decisions', async () => {
    const api = fakeApi(ADMIN);
    mounted = await mount(WorkspaceSandboxPolicy, { workspaceId: 'w1', organizationId: 'o1', api });
    await mounted.flush();
    const pending = part(mounted, 'sandbox-policy-pending')!;
    expect(pending.textContent).toContain('files.example.com:443');
    expect(pending.textContent).toContain('/usr/bin/curl');
    expect([...pending.querySelectorAll('button')].map((b) => b.textContent?.trim())).toEqual([
      'Allow in this sandbox',
      'Allow in this workspace',
      'Reject',
    ]);
    const recent = part(mounted, 'sandbox-policy-recent')!;
    expect(recent.textContent).toContain('pypi.org:443');
    expect(recent.textContent).toContain('Rejected');
    expect(recent.textContent).toContain('by you');

    await mounted.click(buttonNamed(pending, 'Allow in this workspace'));
    await mounted.flush();
    expect(api.answer).toHaveBeenCalledWith('w1', 'ar_1', { session_id: 's1', decision: 'approve', scope: 'workspace' });
    // The host is in the workspace's list now: the page read it again.
    expect(api.workspace).toHaveBeenCalledTimes(2);
    expect(mounted.host.textContent).toContain('No request waits for an answer.');
  });

  it('keeps unsaved edits when a request is allowed in the workspace', async () => {
    const approved = {
      host: 'files.example.com',
      port: 443,
      binaries: ['/usr/bin/curl'],
      protocol: 'rest' as const,
      access: 'read-write' as const,
      note: 'Allowed from an access request by /usr/bin/curl on 2026-12-08',
    };
    const after: PolicyRead = { ...ADMIN, policy: { ...POLICY, allowed: [...POLICY.allowed, approved], version: 2 } };
    const workspace = vi.fn().mockResolvedValueOnce(ADMIN).mockResolvedValue(after);
    const api = fakeApi(ADMIN, { workspace });
    mounted = await mount(WorkspaceSandboxPolicy, { workspaceId: 'w1', organizationId: 'o1', api });
    await mounted.flush();
    // An edit not saved yet.
    const blocked = part(mounted, 'sandbox-policy-blocked')!;
    await mounted.type(blocked.querySelector('input'), 'tracker.example.com');
    await mounted.click(blocked.querySelector('button[type="submit"]'));
    await mounted.click(buttonNamed(part(mounted, 'sandbox-policy-pending')!, 'Allow in this workspace'));
    await mounted.flush();
    // The edit stays, the approved host joins the list, and Save sends the new version.
    expect(part(mounted, 'sandbox-policy-blocked')?.textContent).toContain('tracker.example.com (every port)');
    expect(part(mounted, 'sandbox-policy-allowed')?.textContent).toContain('files.example.com:443');
    const save = part(mounted, 'sandbox-policy-save') as HTMLButtonElement;
    expect(save.disabled).toBe(false);
    await mounted.click(save);
    await mounted.flush();
    expect(api.saveWorkspace).toHaveBeenCalledWith('w1', {
      allowed: [POLICY.allowed[0], approved],
      blocked: [{ host: 'tracker.example.com', port: null }],
      if_version: 2,
    });
  });

  it('says that an answer was sent when the policy is not read again after it', async () => {
    toast.mockClear();
    const workspace = vi
      .fn()
      .mockResolvedValueOnce(ADMIN)
      .mockRejectedValue(errorFromBody(503, { detail: { code: 'UNAVAILABLE', message: 'Try again' } }));
    const api = fakeApi(ADMIN, { workspace });
    mounted = await mount(WorkspaceSandboxPolicy, { workspaceId: 'w1', organizationId: 'o1', api });
    await mounted.flush();
    await mounted.click(buttonNamed(part(mounted, 'sandbox-policy-pending')!, 'Allow in this workspace'));
    await mounted.flush();
    expect(api.answer).toHaveBeenCalledTimes(1);
    const titles = toast.mock.calls.map(([input]) => (input as { title: string }).title);
    expect(titles).toContain('files.example.com:443: Allowed in this workspace');
    expect(titles).toContain('The host is allowed, but the policy was not read again');
    expect(titles).not.toContain('The answer was not sent');
    // The request is answered: it leaves the pending list.
    expect(mounted.host.textContent).toContain('No request waits for an answer.');
  });

  it('takes the approved host as is when nothing was edited', async () => {
    const approved = { ...POLICY.allowed[0], host: 'files.example.com', note: '' };
    const after: PolicyRead = { ...ADMIN, policy: { ...POLICY, allowed: [...POLICY.allowed, approved], version: 2 } };
    const api = fakeApi(ADMIN, { workspace: vi.fn().mockResolvedValueOnce(ADMIN).mockResolvedValue(after) });
    mounted = await mount(WorkspaceSandboxPolicy, { workspaceId: 'w1', organizationId: 'o1', api });
    await mounted.flush();
    await mounted.click(buttonNamed(part(mounted, 'sandbox-policy-pending')!, 'Allow in this workspace'));
    await mounted.flush();
    expect(part(mounted, 'sandbox-policy-allowed')?.textContent).toContain('files.example.com:443');
    expect((part(mounted, 'sandbox-policy-save') as HTMLButtonElement).disabled).toBe(true);
  });

  it('reads more pending requests, and the decisions by state', async () => {
    const pages: Record<string, { items: AccessRequestRecord[]; cursor: string | null }> = {
      first: { items: [request()], cursor: 'c2' },
      c2: { items: [request({ id: 'ar_2', host: 'more.example.com' })], cursor: null },
    };
    const accessRequests = vi.fn(async (_ws: string, params: { state?: string; cursor?: string | null }) => {
      if (params.state === 'pending') return pages[params.cursor ?? 'first'];
      if (params.state === 'closed') {
        return { items: [request({ id: 'ar_9', host: 'gone.example.com', state: 'closed', reason: 'The sandbox is gone' })], cursor: null };
      }
      return { items: params.state === 'rejected' ? [ANSWERED] : [], cursor: null };
    });
    const api = fakeApi(ADMIN, { accessRequests } as Partial<SandboxPolicyApi>);
    mounted = await mount(WorkspaceSandboxPolicy, { workspaceId: 'w1', organizationId: 'o1', api });
    await mounted.flush();
    const states = accessRequests.mock.calls.map(([, params]) => params.state);
    expect(states.sort()).toEqual(['approved', 'closed', 'pending', 'refused', 'rejected']);
    const recent = part(mounted, 'sandbox-policy-recent')!;
    expect(recent.textContent).toContain('pypi.org:443');
    expect(recent.textContent).toContain('gone.example.com:443');
    expect(recent.textContent).toContain('The sandbox is gone');

    expect(part(mounted, 'sandbox-policy-pending')?.textContent).not.toContain('more.example.com');
    await mounted.click(part(mounted, 'sandbox-policy-pending-more'));
    await mounted.flush();
    expect(part(mounted, 'sandbox-policy-pending')?.textContent).toContain('more.example.com:443');
    expect(part(mounted, 'sandbox-policy-pending-more')).toBeNull();
  });

  it('hides the requests and the editing from a member who only reads', async () => {
    const api = fakeApi({ policy: POLICY, rights: { update: false, approve: false } });
    mounted = await mount(WorkspaceSandboxPolicy, { workspaceId: 'w1', organizationId: 'o1', api });
    await mounted.flush();
    expect(part(mounted, 'sandbox-policy-pending')).toBeNull();
    expect(part(mounted, 'sandbox-policy-save')).toBeNull();
    expect(api.accessRequests).not.toHaveBeenCalled();
    expect(mounted.host.textContent).toContain("Only the workspace's admins change it.");
  });

  it("says that the organization's policy is not readable, and shows what it allows", async () => {
    const api = fakeApi(ADMIN, {
      organization: vi.fn(async () => {
        throw errorFromBody(404, { detail: 'Not found' });
      }),
      effective: vi.fn(async () => ({
        ...EFFECTIVE,
        rules: [{ ...EFFECTIVE.inactive[0].rule, name: 'abi_org_1', host: 'docs.example.com', source: 'organization' }],
      })),
    });
    mounted = await mount(WorkspaceSandboxPolicy, { workspaceId: 'w1', organizationId: 'o1', api });
    await mounted.flush();
    expect(mounted.host.textContent).toContain("You cannot read the organization's sandbox policy.");
    expect(mounted.host.textContent).toContain('docs.example.com:443');
  });

  it('says so when the workspace does not offer agent sessions', async () => {
    const api = fakeApi(ADMIN, {
      workspace: vi.fn(async () => {
        throw errorFromBody(404, { detail: 'Not found' });
      }),
    });
    mounted = await mount(WorkspaceSandboxPolicy, { workspaceId: 'w1', organizationId: 'o1', api });
    await mounted.flush();
    expect(mounted.host.textContent).toContain('Agent sessions are not offered in this workspace');
  });
});
