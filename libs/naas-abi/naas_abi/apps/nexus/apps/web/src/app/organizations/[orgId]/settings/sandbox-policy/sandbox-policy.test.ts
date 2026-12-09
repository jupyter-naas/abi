// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { errorFromBody } from '@/lib/agent-sessions/api';
import type { PolicyRead, SandboxPolicyApi } from '@/lib/agent-sessions/sandbox-policy';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
vi.mock('next/navigation', () => ({ useParams: () => ({ orgId: 'o1' }), usePathname: () => '/organizations/o1/settings/sandbox-policy' }));

import { OrgSandboxPolicy } from './sandbox-policy';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const READ: PolicyRead = {
  policy: {
    container: 'abi:nexus:organization/o1',
    level: 'organization',
    allowed: [],
    blocked: [{ host: '*.blocked.example', port: null }],
    may_allow: [],
    access_requests: true,
    direct_on_machines: false,
    version: 2,
    updated_by: null,
    updated_at: null,
  },
  rights: { update: true, approve: true },
};

function fakeApi(over: Partial<SandboxPolicyApi> = {}): SandboxPolicyApi {
  return {
    organization: vi.fn(async () => READ),
    saveOrganization: vi.fn(async (_org: string, input: { blocked: unknown; may_allow: unknown; allowed: unknown; access_requests: boolean }) => ({
      policy: { ...READ.policy, ...(input as object), version: 3 },
      sandboxes: { updated: 2, failed: 0, pending: 0 },
    })),
    ...over,
  } as unknown as SandboxPolicyApi;
}

const field = (m: Mounted, testId: string) => m.host.querySelector(`[data-testid="${testId}"]`) as HTMLElement;

describe('Organization › Sandbox policy', () => {
  it('sets a block and a boundary, and saves at the version read', async () => {
    const api = fakeApi();
    mounted = await mount(OrgSandboxPolicy, { orgId: 'o1', api });
    await mounted.flush();
    expect(field(mounted, 'sandbox-policy-blocked').textContent).toContain('*.blocked.example (every port)');
    const save = field(mounted, 'sandbox-policy-save') as HTMLButtonElement;
    expect(save.disabled).toBe(true);

    // A block of one port.
    const blocked = field(mounted, 'sandbox-policy-blocked');
    await mounted.type(blocked.querySelector('input'), 'Files.Example.com:8080');
    await mounted.click(blocked.querySelector('button[type="submit"]'));
    expect(blocked.textContent).toContain('files.example.com:8080');
    // The boundary.
    const boundary = field(mounted, 'sandbox-policy-boundary');
    await mounted.type(boundary.querySelector('input'), '*.example.com');
    await mounted.click(boundary.querySelector('button[type="submit"]'));
    // A URL is refused before the save.
    await mounted.type(boundary.querySelector('input'), 'https://example.com');
    await mounted.click(boundary.querySelector('button[type="submit"]'));
    expect(boundary.querySelector('[role="alert"]')?.textContent).toContain('no scheme');

    expect(save.disabled).toBe(false);
    await mounted.click(save);
    await mounted.flush();
    expect(api.saveOrganization).toHaveBeenCalledWith('o1', {
      allowed: [],
      blocked: [
        { host: '*.blocked.example', port: null },
        { host: 'files.example.com', port: 8080 },
      ],
      may_allow: [{ host: '*.example.com', port: null }],
      access_requests: true,
      direct_on_machines: false,
      if_version: 2,
    });
    expect((field(mounted, 'sandbox-policy-save') as HTMLButtonElement).disabled).toBe(true);
  });

  it('turns direct mode on enrolled machines on and off, off by default', async () => {
    const api = fakeApi();
    mounted = await mount(OrgSandboxPolicy, { orgId: 'o1', api });
    await mounted.flush();
    const box = () => field(mounted!, 'sandbox-policy-direct-mode') as HTMLInputElement;
    expect(box().checked).toBe(false);
    expect(mounted.host.textContent).not.toContain('this policy does not apply');
    await mounted.click(box());
    expect(box().checked).toBe(true);
    // What it gives the agent, before the save.
    expect(mounted.host.textContent).toContain("the agent has the user's files and logins on that machine");
    await mounted.click(field(mounted, 'sandbox-policy-save'));
    await mounted.flush();
    expect(api.saveOrganization).toHaveBeenLastCalledWith('o1', expect.objectContaining({ direct_on_machines: true, if_version: 2 }));
    expect(box().checked).toBe(true);
    // And off again.
    await mounted.click(box());
    await mounted.click(field(mounted, 'sandbox-policy-save'));
    await mounted.flush();
    expect(api.saveOrganization).toHaveBeenLastCalledWith('o1', expect.objectContaining({ direct_on_machines: false }));
  });

  it('shows the switch read only to someone who may not change it', async () => {
    const api = fakeApi({
      organization: vi.fn(async () => ({ policy: { ...READ.policy, direct_on_machines: true }, rights: { update: false, approve: false } })),
    });
    mounted = await mount(OrgSandboxPolicy, { orgId: 'o1', api });
    await mounted.flush();
    const box = field(mounted, 'sandbox-policy-direct-mode') as HTMLInputElement;
    expect(box.checked).toBe(true);
    expect(box.disabled).toBe(true);
  });

  it('shows the message of a refused save', async () => {
    const api = fakeApi({
      saveOrganization: vi.fn(async () => {
        throw errorFromBody(409, { detail: { code: 'SANDBOX_POLICY_CONFLICT', message: 'changed' } });
      }),
    });
    mounted = await mount(OrgSandboxPolicy, { orgId: 'o1', api });
    await mounted.flush();
    await mounted.click(field(mounted, 'sandbox-policy-access-requests'));
    await mounted.click(field(mounted, 'sandbox-policy-save'));
    await mounted.flush();
    expect(mounted.host.querySelector('[role="alert"]')?.textContent).toContain('changed since you opened it');
  });

  it('says so when the organization does not offer agent sessions', async () => {
    const api = fakeApi({
      organization: vi.fn(async () => {
        throw errorFromBody(404, { detail: 'Not found' });
      }),
    });
    mounted = await mount(OrgSandboxPolicy, { orgId: 'o1', api });
    await mounted.flush();
    expect(mounted.host.textContent).toContain('Agent sessions are not offered in this organization');
    expect(mounted.host.querySelector('[data-testid="sandbox-policy-save"]')).toBeNull();
  });

  it('is read only for someone who may not change it', async () => {
    const api = fakeApi({ organization: vi.fn(async () => ({ ...READ, rights: { update: false, approve: false } })) });
    mounted = await mount(OrgSandboxPolicy, { orgId: 'o1', api });
    await mounted.flush();
    expect(mounted.host.querySelector('[data-testid="sandbox-policy-save"]')).toBeNull();
    expect(mounted.host.querySelector('form')).toBeNull();
    expect(mounted.host.textContent).toContain("Only the organization's admins change it.");
  });
});
