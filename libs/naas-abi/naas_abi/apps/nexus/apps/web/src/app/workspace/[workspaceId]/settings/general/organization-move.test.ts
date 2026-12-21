import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ authFetch: vi.fn() }));
vi.mock('@/stores/auth', () => ({ authFetch: api.authFetch }));

import {
  blockerMessage,
  fetchMovePlan,
  losingLabel,
  moveTargets,
  moveWorkspace,
  planSections,
  refreshAfterMove,
  type MovePlan,
} from './organization-move';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';

const t = testTranslator('en');
/** A `Text` in English, as `useText()` shows it. */
const text = (value: Text) => (typeof value === 'string' ? value : t(value.key as never, value.values as never));
/** The sections as the confirmation shows them. */
const shown = (sections: ReturnType<typeof planSections>) =>
  sections.map((section) => ({ ...section, title: text(section.title), lines: section.lines.map(text) }));

const ORGS = [
  { id: 'org-1', name: 'Acme', currentUserRole: 'admin' },
  { id: 'org-2', name: 'Beta', currentUserRole: 'owner' },
  { id: 'org-3', name: 'Corp', currentUserRole: 'member' },
  { id: 'org-4', name: 'Delta', currentUserRole: null },
];

const PLAN: MovePlan = {
  workspace_id: 'ws-1',
  to_organization: 'org-2',
  from_organization: 'org-1',
  workspace_name: 'Alpha',
  allowed: true,
  blockers: [],
  dropped: [{ section: 'org_files', item: 'read' }],
  trimmed: [
    { section: 'features', item: 'files' },
    { section: 'agents', item: 'acme/Writer' },
  ],
  detached: [
    { policy_id: 'p-1', policy_name: 'Acme readers', principal_id: 'u-1', scope: 'w' },
    { policy_id: 'p-1', policy_name: 'Acme readers', principal_id: 'u-2', scope: 'w' },
  ],
  invitations: [
    { id: 'i-1', email: 'new@example.org', whole: true },
    { id: 'i-2', email: 'both@example.org', whole: false },
  ],
  skills_kept: [{ id: 's-1', name: 'Quote' }],
  analytics_history: true,
  active_views: 2,
};

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

beforeEach(() => api.authFetch.mockReset());

describe('moveTargets', () => {
  it("offers an admin of the workspace's organization the other organizations they administer, A to Z", () => {
    expect(moveTargets(ORGS, { organizationId: 'org-1' }, false)).toEqual([{ id: 'org-2', label: 'Beta' }]);
  });

  it("offers nothing to who does not administer the workspace's organization", () => {
    expect(moveTargets(ORGS, { organizationId: 'org-3' }, false)).toEqual([]);
    expect(moveTargets(ORGS, { organizationId: 'org-4' }, false)).toEqual([]);
  });

  it('offers nothing when the caller administers no other organization', () => {
    expect(moveTargets([ORGS[0], ORGS[2]], { organizationId: 'org-1' }, false)).toEqual([]);
  });

  it('offers the platform admin every other organization listed', () => {
    expect(moveTargets(ORGS, { organizationId: 'org-1' }, true).map((t) => t.id)).toEqual([
      'org-2',
      'org-3',
      'org-4',
    ]);
  });

  it('moves a workspace in no organization for the platform admin only', () => {
    expect(moveTargets(ORGS, { organizationId: null }, false)).toEqual([]);
    expect(moveTargets(ORGS, {}, true)).toHaveLength(4);
  });
});

describe('planSections', () => {
  it('lists what is dropped, trimmed, detached, cancelled, kept and ended, without repeats', () => {
    const sections = shown(planSections(PLAN, 'Acme'));
    expect(sections.map((s) => s.key)).toEqual(['dropped', 'trimmed', 'detached', 'invitations', 'kept', 'views']);
    expect(sections[0]).toEqual({
      key: 'dropped',
      title: 'No longer given by Acme',
      lines: ['Organization files: read'],
    });
    expect(sections[1].lines).toEqual(['Features: files', 'Agents: acme/Writer']);
    expect(sections[2].lines).toEqual(['Acme readers']);
    expect(sections[3].lines).toEqual(['new@example.org', 'both@example.org (keeps the invitation to Acme)']);
    expect(sections[4].lines).toEqual(['Skill: Quote', 'The analytics history of this workspace']);
    expect(sections[5].lines).toEqual(['2 view-as sessions on this workspace']);
  });

  it('leaves out what the move does not touch', () => {
    const quiet = { ...PLAN, dropped: [], trimmed: [], detached: [], invitations: [], skills_kept: [], analytics_history: false, active_views: 0 };
    expect(planSections(quiet, 'Acme')).toEqual([]);
  });
});

describe('losingLabel', () => {
  it('names a person the move takes out, with their role in the old organization', () => {
    expect(text(losingLabel({ user_id: 'u-1', name: 'Ada', email: 'ada@example.org', role: 'admin' }, 'Acme'))).toBe(
      'Ada · ada@example.org (admin of Acme)'
    );
    expect(text(losingLabel({ user_id: 'u-2', name: null, email: 'bo@example.org', role: 'owner' }, 'Acme'))).toBe(
      'bo@example.org (owner of Acme)'
    );
    expect(text(losingLabel({ user_id: 'u-3', name: null, email: null, role: 'admin' }, 'Acme'))).toBe(
      'u-3 (admin of Acme)'
    );
  });
});

describe('the move API', () => {
  it('reads the plan, changing nothing', async () => {
    api.authFetch.mockResolvedValue(json(200, PLAN));
    expect(await fetchMovePlan('ws-1', 'org-2')).toEqual({ ok: true, value: PLAN });
    expect(api.authFetch).toHaveBeenCalledWith('/api/workspaces/ws-1/move?organization_id=org-2', { cache: 'no-store' });
  });

  it('says why a plan is refused, as the API says it', async () => {
    api.authFetch.mockResolvedValue(
      json(409, { detail: { reason: 'organization_not_ready', message: 'Not set up yet', blockers: ['organization_not_ready'] } })
    );
    expect(await fetchMovePlan('ws-1', 'org-2')).toEqual({ ok: false, reason: 'organization_not_ready', message: 'Not set up yet' });
  });

  it('moves it with a POST, and says a failed move changed nothing', async () => {
    api.authFetch.mockResolvedValueOnce(json(200, { from_organization: 'org-1', to_organization: 'org-2' }));
    expect(await moveWorkspace('ws-1', 'org-2')).toMatchObject({ ok: true });
    const [, init] = api.authFetch.mock.calls[0];
    expect(init).toMatchObject({ method: 'POST', body: JSON.stringify({ organization_id: 'org-2' }) });

    api.authFetch.mockResolvedValueOnce(new Response('', { status: 500 }));
    expect(await moveWorkspace('ws-1', 'org-2')).toEqual({
      ok: false,
      reason: 'move_failed',
      message: blockerMessage('move_failed'),
    });
    api.authFetch.mockRejectedValueOnce(new TypeError('offline'));
    expect(await moveWorkspace('ws-1', 'org-2')).toMatchObject({ ok: false, reason: 'move_failed' });
  });

  it('sends whom the move keeps, when asked', async () => {
    api.authFetch.mockResolvedValueOnce(json(200, { from_organization: 'org-1', to_organization: 'org-2', kept: [] }));
    await moveWorkspace('ws-1', 'org-2', []);
    expect(api.authFetch.mock.calls[0][1]).toMatchObject({
      body: JSON.stringify({ organization_id: 'org-2', keep: [] }),
    });
  });

  it('refreshes the workspaces, the organizations and the permissions after a move', async () => {
    const refresh = { fetchWorkspaces: vi.fn(async () => undefined), fetchOrganizations: vi.fn(async () => undefined), invalidatePermissions: vi.fn() };
    await refreshAfterMove(refresh);
    expect(refresh.invalidatePermissions).toHaveBeenCalledOnce();
    expect(refresh.fetchWorkspaces).toHaveBeenCalledOnce();
    expect(refresh.fetchOrganizations).toHaveBeenCalledOnce();
  });
});
