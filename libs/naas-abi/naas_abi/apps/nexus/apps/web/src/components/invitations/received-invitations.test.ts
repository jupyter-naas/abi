// @vitest-environment jsdom
/**
 * The invitations waiting for my consent (#905): shown once signed in, each with who asks,
 * where and at which level; Accept joins (then the page reloads, to show where), Decline gives
 * nothing; a refusal is said as the API words it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { ReceivedInvitation, ReceivedInvitationsApi } from '@/lib/received-invitations';
import { useAuthStore } from '@/stores/auth';
import { ReceivedInvitations } from './received-invitations';

const ACME: ReceivedInvitation = {
  id: 'minv_1',
  organization: 'Acme',
  workspaces: [{ name: 'Research', admin: false }],
  level: 'viewer',
  orgAdmin: false,
  invitedBy: 'Ada',
};

function fakeApi(items: ReceivedInvitation[], over: Partial<ReceivedInvitationsApi> = {}) {
  const calls: string[] = [];
  const api: ReceivedInvitationsApi = {
    list: vi.fn(async () => items),
    accept: vi.fn(async (id: string) => void calls.push(`accept ${id}`)),
    decline: vi.fn(async (id: string) => void calls.push(`decline ${id}`)),
    ...over,
  };
  return { api, calls };
}

let mounted: Mounted | null = null;
beforeEach(() => useAuthStore.setState({ isAuthenticated: true }));
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  useAuthStore.setState({ isAuthenticated: false });
});

const items = () => [...mounted!.host.querySelectorAll('[data-received-invitation]')];
const button = (label: string) =>
  [...mounted!.host.querySelectorAll('button')].find((b) => b.textContent === label) as HTMLButtonElement;

describe('ReceivedInvitations', () => {
  it('asks nothing and shows nothing until signed in, then each invitation', async () => {
    useAuthStore.setState({ isAuthenticated: false });
    const { api } = fakeApi([ACME]);
    mounted = await mount(ReceivedInvitations, { api, onAccepted: () => undefined });
    await mounted.flush();
    expect(api.list).not.toHaveBeenCalled();
    expect(items()).toEqual([]);
    await act(async () => useAuthStore.setState({ isAuthenticated: true }));
    await mounted.flush();
    expect(items().map((i) => i.querySelector('p')?.textContent)).toEqual([
      'Ada invited you to join Acme as a Viewer (Research).',
    ]);
  });

  it('joins on Accept, then reloads; gives nothing on Decline', async () => {
    const { api, calls } = fakeApi([ACME, { ...ACME, id: 'minv_2', organization: 'Globex' }]);
    const onAccepted = vi.fn();
    mounted = await mount(ReceivedInvitations, { api, onAccepted });
    await mounted.flush();
    await act(async () => button('Decline').click());
    await mounted.flush();
    expect(calls).toEqual(['decline minv_1']);
    expect(items()).toHaveLength(1);
    await act(async () => button('Accept').click());
    await mounted.flush();
    expect(calls).toEqual(['decline minv_1', 'accept minv_2']);
    expect(onAccepted).toHaveBeenCalledTimes(1);
  });

  it('says why an accept was refused, and keeps the invitation', async () => {
    const { api } = fakeApi([ACME], {
      accept: vi.fn(async () => {
        throw new Error('This invitation can no longer be accepted');
      }),
    });
    const onAccepted = vi.fn();
    mounted = await mount(ReceivedInvitations, { api, onAccepted });
    await mounted.flush();
    await act(async () => button('Accept').click());
    await mounted.flush();
    expect(mounted.host.querySelector('[role="alert"]')?.textContent).toBe(
      'This invitation can no longer be accepted'
    );
    expect(items()).toHaveLength(1);
    expect(onAccepted).not.toHaveBeenCalled();
  });
});
