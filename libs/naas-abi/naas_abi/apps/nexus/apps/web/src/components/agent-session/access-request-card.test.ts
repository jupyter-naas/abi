// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { AccessRequestView } from '@/lib/agent-sessions/reducer';
import { AccessRequestCard } from './request-cards';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const REQUEST: AccessRequestView = {
  kind: 'access',
  requestId: 'ar_1',
  seq: 4,
  turnId: null,
  toolCallId: null,
  host: 'api.example.com',
  port: 443,
  binary: '/usr/bin/curl',
  rule: { name: 'allow_api', protocol: 'rest', access: 'read-write', binaries: ['/usr/bin/curl'] },
  container: 'abi:nexus:workspace/w1',
  sandbox: 'sb-1',
  answer: null,
  closed: false,
  truncated: false,
};

const buttons = (m: Mounted) => [...m.host.querySelectorAll('button')].map((b) => b.textContent?.trim());

describe('AccessRequestCard', () => {
  it('shows the host, the process and the proposed rule', async () => {
    mounted = await mount(AccessRequestCard, {
      request: REQUEST,
      readOnly: false,
      currentUserId: 'u1',
      rights: null,
      onAnswer: vi.fn(),
    });
    const text = mounted.host.textContent ?? '';
    expect(text).toContain("The agent's sandbox asks for network access");
    expect(text).toContain('api.example.com:443');
    expect(text).toContain('/usr/bin/curl');
    expect(text).toContain('HTTP, read-write');
    // Rights not read yet: the owner may reject.
    expect(buttons(mounted)).toEqual(['Reject']);
  });

  it('lets the owner reject, and says that a workspace admin must approve', async () => {
    const onAnswer = vi.fn(async () => true);
    mounted = await mount(AccessRequestCard, {
      request: REQUEST,
      readOnly: false,
      currentUserId: 'u1',
      rights: { approve: false, allow_in_workspace: false },
      onAnswer,
    });
    expect(buttons(mounted)).toEqual(['Reject']);
    expect(mounted.host.textContent).toContain('A workspace admin must approve it.');
    await mounted.click(mounted.host.querySelector('button'));
    expect(onAnswer).toHaveBeenCalledWith('ar_1', 'reject', undefined);
  });

  it('shows the approve buttons to a holder of ApproveAccess', async () => {
    const onAnswer = vi.fn(async () => true);
    mounted = await mount(AccessRequestCard, {
      request: REQUEST,
      readOnly: false,
      currentUserId: 'u1',
      rights: { approve: true, allow_in_workspace: true },
      onAnswer,
    });
    expect(buttons(mounted)).toEqual(['Allow in this sandbox', 'Allow in this workspace', 'Reject']);
    expect(mounted.host.textContent).not.toContain('must approve');
    await mounted.click([...mounted.host.querySelectorAll('button')][1]);
    expect(onAnswer).toHaveBeenCalledWith('ar_1', 'approve', 'workspace');
  });

  it('closes with its answer, and shows who gave it', async () => {
    mounted = await mount(AccessRequestCard, {
      request: { ...REQUEST, answer: { outcome: 'approved', scope: 'sandbox', by: 'user:u2' } },
      readOnly: false,
      currentUserId: 'u1',
      rights: { approve: true, allow_in_workspace: true },
      onAnswer: vi.fn(),
    });
    expect(buttons(mounted)).toEqual([]);
    expect(mounted.host.querySelector('[data-answer]')?.textContent).toBe('Allowed in this sandbox (by another person)');
  });

  it('has no button in a read-only view', async () => {
    mounted = await mount(AccessRequestCard, {
      request: REQUEST,
      readOnly: true,
      currentUserId: 'u1',
      rights: { approve: true, allow_in_workspace: true },
      onAnswer: vi.fn(),
    });
    expect(buttons(mounted)).toEqual([]);
    expect(mounted.host.textContent).toContain('Waits for an answer');
  });
});
