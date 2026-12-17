import { describe, expect, it, vi } from 'vitest';
import { createReceivedInvitationsApi, invitationText, readReceivedInvitations } from './received-invitations';

const ITEM = {
  id: 'minv_1',
  organization: { id: 'acme', name: 'Acme' },
  workspaces: [
    { id: 'ws-1', name: 'Research', admin: true },
    { id: 'ws-2', name: 'Sales', admin: false },
  ],
  level: 'member',
  org_admin: false,
  invited_by: { id: 'usr_ada', name: 'Ada' },
  created_at: '2026-11-24T10:00:00',
};

describe('the invitations waiting for my consent (#905)', () => {
  it('are read from the answer, anything malformed left out', () => {
    expect(readReceivedInvitations({ items: [ITEM, { nope: true }] })).toEqual([
      {
        id: 'minv_1',
        organization: 'Acme',
        workspaces: [
          { name: 'Research', admin: true },
          { name: 'Sales', admin: false },
        ],
        level: 'member',
        orgAdmin: false,
        invitedBy: 'Ada',
      },
    ]);
    expect(readReceivedInvitations(null)).toEqual([]);
  });

  it('say who asks, where and at which level in that organization', () => {
    const [invitation] = readReceivedInvitations({ items: [ITEM] });
    expect(invitationText(invitation)).toBe(
      'Ada invited you to join Acme as a Member (Research, as its admin; Sales).'
    );
    expect(
      invitationText({ ...invitation, invitedBy: null, workspaces: [], orgAdmin: true, level: null })
    ).toBe('Someone invited you to join Acme as an admin of the organization.');
    expect(invitationText({ ...invitation, organization: null, workspaces: [{ name: 'Solo', admin: false }] })).toBe(
      'Ada invited you to join Solo as a Member (Solo).'
    );
  });

  it('are listed, accepted and declined by their id', async () => {
    const fetcher = vi.fn(async (url: string, options?: RequestInit) => {
      if (url === '/api/invitations/received') return new Response(JSON.stringify({ items: [ITEM] }), { status: 200 });
      if (options?.method === 'POST' && url.endsWith('/accept')) return new Response('{"status":"accepted"}', { status: 200 });
      if (options?.method === 'POST' && url.endsWith('/decline')) return new Response('{"status":"declined"}', { status: 200 });
      return new Response(JSON.stringify({ detail: 'This invitation can no longer be accepted' }), { status: 403 });
    });
    const api = createReceivedInvitationsApi(fetcher);
    expect((await api.list()).map((i) => i.id)).toEqual(['minv_1']);
    await api.accept('minv_1');
    await api.decline('minv/2');
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
      '/api/invitations/received',
      '/api/invitations/received/minv_1/accept',
      '/api/invitations/received/minv%2F2/decline',
    ]);
    const refused = createReceivedInvitationsApi(
      async () => new Response(JSON.stringify({ detail: 'This invitation can no longer be accepted' }), { status: 403 })
    );
    await expect(refused.accept('minv_1')).rejects.toThrow('This invitation can no longer be accepted');
  });
});
