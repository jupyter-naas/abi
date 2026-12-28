// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CATALOG_LANGUAGES } from '@/i18n/config';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
// The config preseeding, the GitHub link and the group list read the API: not under test here.
// The wallpaper editor stands in: its props are kept, and the page's Save and Discard reach it.
const wallpaper = vi.hoisted(() => ({
  props: null as null | { control?: { current: unknown }; onDirtyChange?: (dirty: boolean) => void },
  save: null as unknown as ReturnType<typeof import('vitest').vi.fn>,
  discard: null as unknown as ReturnType<typeof import('vitest').vi.fn>,
}));
vi.mock('../../home/components/background-image-editor', () => ({
  BackgroundImageEditor: (props: typeof wallpaper.props) => {
    wallpaper.props = props;
    if (props?.control) props.control.current = { save: wallpaper.save, discard: wallpaper.discard };
    return null;
  },
}));
vi.mock('./workspace-configuration', () => ({ WorkspaceConfiguration: () => null }));
vi.mock('./github-link', () => ({ GitHubLinkSettings: () => null }));
vi.mock('@/lib/home-background', () => ({ fetchCurrentBackgroundImage: vi.fn(async () => undefined) }));
vi.mock('@/lib/workspace-groups', () => ({ existingWorkspaceGroups: vi.fn(async () => ['Audit']) }));
// The organizations the Organization field lists: two, the workspace's own among them, with
// the caller's role in each (none unless a test says so).
const orgs = vi.hoisted(() => ({
  state: {
    organizations: [] as { id: string; name: string; slug: string; currentUserRole?: string | null }[],
    fetchOrganizations: (async () => undefined) as () => Promise<void>,
  },
}));
vi.mock('@/stores/organization', () => ({
  useOrganizationStore: (select: (state: typeof orgs.state) => unknown) => select(orgs.state),
}));
// Whether the caller is the platform admin (GET /api/admin/me).
const access = vi.hoisted(() => ({ value: 'denied' as 'checking' | 'authorized' | 'denied' }));
vi.mock('@/hooks/use-superadmin-access', () => ({ useSuperadminAccess: () => access.value }));
// The move's plan and the move itself (organization-move.test.ts covers their requests).
const move = vi.hoisted(() => ({
  fetchMovePlan: null as unknown as ReturnType<typeof import('vitest').vi.fn>,
  moveWorkspace: null as unknown as ReturnType<typeof import('vitest').vi.fn>,
}));
vi.mock('./organization-move', async (original) => ({
  ...(await original<typeof import('./organization-move')>()),
  fetchMovePlan: (...args: unknown[]) => move.fetchMovePlan(...args),
  moveWorkspace: (...args: unknown[]) => move.moveWorkspace(...args),
}));

import { clearPageState } from '@/lib/page-state';
import { clearResources } from '@/lib/resource-cache';
import { clearViewFlag } from '@/lib/view-flag';
import { navigation } from '@/lib/view-model';
import { usePermissionCache } from '@/lib/permission-cache';
import { useAuthStore, type User } from '@/stores/auth';
import { DEFAULT_THEME, useWorkspaceStore, type Workspace } from '@/stores/workspace';
import GeneralSettingsPage from './page';

const WORKSPACE = {
  id: 'ws-1',
  name: 'Alpha',
  slug: 'alpha',
  description: 'The first one',
  group: 'Audit',
  theme: DEFAULT_THEME,
  branches: [],
  currentBranchId: 'main',
  createdAt: new Date(),
  updatedAt: new Date(),
  currentUserRole: 'admin',
} as Workspace;

let mounted: Mounted | null = null;

/** A plan of moving ws-1 from org-1 to org-2, with something in most sections. */
function plan() {
  return {
    workspace_id: 'ws-1',
    to_organization: 'org-2',
    from_organization: 'org-1',
    workspace_name: 'Alpha',
    allowed: true,
    blockers: [],
    dropped: [{ section: 'org_files', item: 'read' }],
    trimmed: [],
    detached: [],
    invitations: [{ id: 'i-1', email: 'new@example.org', whole: true }],
    skills_kept: [{ id: 's-1', name: 'Quote' }],
    analytics_history: false,
    active_views: 0,
  };
}

const admin: User = { id: 'admin', email: 'admin@example.invalid', name: 'Admin', createdAt: new Date() };

beforeEach(() => {
  // Page drafts belong to a signed-in session (lib/page-state.ts), as Organization › General's.
  clearViewFlag();
  useAuthStore.setState({ user: null, view: null, viewer: null, csrfToken: null, isAuthenticated: false });
  useAuthStore.setState({ user: admin, csrfToken: 'csrf-admin', isAuthenticated: true });
  clearPageState();
  clearResources();
  useWorkspaceStore.setState({ workspaces: [WORKSPACE], currentWorkspaceId: 'ws-1' });
  wallpaper.save = vi.fn(async () => true);
  wallpaper.discard = vi.fn();
  orgs.state.organizations = [
    { id: 'org-1', name: 'Acme', slug: 'acme' },
    { id: 'org-2', name: 'Beta', slug: 'beta' },
  ];
  orgs.state.fetchOrganizations = vi.fn(async () => undefined);
  access.value = 'denied';
  move.fetchMovePlan = vi.fn();
  move.moveWorkspace = vi.fn();
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

async function open() {
  mounted = await mount(GeneralSettingsPage, {});
  await mounted.flush();
  return mounted;
}

const label = (m: Mounted, id: string) => m.host.querySelector(`label[for="${id}"]`)?.textContent;

describe('Workspace › General', () => {
  it('lays out Name and Slug side by side, then Organization and Workspace Group', async () => {
    const m = await open();
    const fields = [...m.host.querySelectorAll('.account-profile-form-grid > .account-profile-field label')].map(
      (l) => l.textContent
    );
    expect(fields).toEqual(['Name', 'Slug', 'Organization', 'Workspace Group']);
    expect(label(m, 'workspace-name')).toBe('Name');
    expect(label(m, 'workspace-group')).toBe('Workspace Group');
  });

  it("shows the workspace's organization read-only to who may not move it, without a hint", async () => {
    useWorkspaceStore.setState({ workspaces: [{ ...WORKSPACE, organizationId: 'org-2' }], currentWorkspaceId: 'ws-1' });
    orgs.state.organizations[1].currentUserRole = 'member';
    const m = await open();
    const select = m.host.querySelector('#workspace-organization') as HTMLSelectElement;
    expect([...select.options].map((o) => o.textContent)).toEqual(['Acme', 'Beta']);
    expect(select.value).toBe('org-2');
    expect(select.disabled).toBe(true);
    expect(m.host.querySelector('[data-workspace-organization] .account-profile-field-hint')).toBeNull();
  });

  it('stays read-only for an admin of a single organization', async () => {
    useWorkspaceStore.setState({ workspaces: [{ ...WORKSPACE, organizationId: 'org-1' }], currentWorkspaceId: 'ws-1' });
    orgs.state.organizations = [{ id: 'org-1', name: 'Acme', slug: 'acme', currentUserRole: 'owner' }];
    const m = await open();
    const select = m.host.querySelector('#workspace-organization') as HTMLSelectElement;
    expect(select.disabled).toBe(true);
    expect([...select.options].map((o) => o.textContent)).toEqual(['Acme']);
  });

  it('offers an admin of both organizations the move, and a platform admin every organization', async () => {
    useWorkspaceStore.setState({ workspaces: [{ ...WORKSPACE, organizationId: 'org-1' }], currentWorkspaceId: 'ws-1' });
    orgs.state.organizations = [
      { id: 'org-1', name: 'Acme', slug: 'acme', currentUserRole: 'admin' },
      { id: 'org-2', name: 'Beta', slug: 'beta', currentUserRole: 'owner' },
      { id: 'org-3', name: 'Corp', slug: 'corp', currentUserRole: 'member' },
    ];
    let m = await open();
    let select = m.host.querySelector('#workspace-organization') as HTMLSelectElement;
    expect(select.disabled).toBe(false);
    expect([...select.options].map((o) => o.textContent)).toEqual(['Acme', 'Beta']);
    expect(m.host.querySelector('[data-workspace-organization]')?.textContent).toContain('move this workspace');
    await m.unmount();

    access.value = 'authorized';
    m = await open();
    select = m.host.querySelector('#workspace-organization') as HTMLSelectElement;
    expect([...select.options].map((o) => o.textContent)).toEqual(['Acme', 'Beta', 'Corp']);
  });

  it('asks before moving: the confirmation lists what the move changes, then moves and refreshes', async () => {
    useWorkspaceStore.setState({ workspaces: [{ ...WORKSPACE, organizationId: 'org-1' }], currentWorkspaceId: 'ws-1' });
    orgs.state.organizations[0].currentUserRole = 'admin';
    orgs.state.organizations[1].currentUserRole = 'admin';
    move.fetchMovePlan.mockResolvedValue({ ok: true, value: plan() });
    move.moveWorkspace.mockResolvedValue({ ok: true, value: { from_organization: 'org-1', to_organization: 'org-2' } });
    const fetchWorkspaces = vi.fn(async () => undefined);
    const realFetchWorkspaces = useWorkspaceStore.getState().fetchWorkspaces;
    useWorkspaceStore.setState({ fetchWorkspaces });
    const invalidate = vi.spyOn(usePermissionCache.getState(), 'invalidate');
    const m = await open();

    await m.select(m.host.querySelector('#workspace-organization'), 'org-2');
    await m.flush();
    expect(move.fetchMovePlan).toHaveBeenCalledWith('ws-1', 'org-2');
    const dialog = document.querySelector('[data-move-plan]');
    expect(dialog?.textContent).toContain('No longer given by Acme');
    expect(dialog?.textContent).toContain('Organization files: read');
    expect(dialog?.textContent).toContain('Pending invitations cancelled');
    expect(dialog?.textContent).toContain('Skill: Quote');
    // The field still names where the workspace is until the move is made.
    expect((m.host.querySelector('#workspace-organization') as HTMLSelectElement).value).toBe('org-1');

    const confirm = document.querySelector('[data-move-confirm]') as HTMLButtonElement;
    expect(confirm.disabled).toBe(false);
    await m.click(confirm);
    await m.flush();
    expect(move.moveWorkspace).toHaveBeenCalledWith('ws-1', 'org-2');
    expect(fetchWorkspaces).toHaveBeenCalled();
    expect(orgs.state.fetchOrganizations).toHaveBeenCalled();
    expect(invalidate).toHaveBeenCalled();
    expect(document.querySelector('[data-move-plan]')).toBeNull();
    invalidate.mockRestore();
    useWorkspaceStore.setState({ fetchWorkspaces: realFetchWorkspaces });
  });

  it('keeps the people the move takes out, ticked, and moves without the one unticked', async () => {
    useWorkspaceStore.setState({ workspaces: [{ ...WORKSPACE, organizationId: 'org-1' }], currentWorkspaceId: 'ws-1' });
    orgs.state.organizations[0].currentUserRole = 'admin';
    orgs.state.organizations[1].currentUserRole = 'admin';
    move.fetchMovePlan.mockResolvedValue({
      ok: true,
      value: {
        ...plan(),
        losing: [
          { user_id: 'u-1', name: 'Ada', email: 'ada@example.org', role: 'admin' },
          { user_id: 'u-2', name: 'Bo', email: 'bo@example.org', role: 'owner' },
        ],
      },
    });
    move.moveWorkspace.mockResolvedValue({ ok: true, value: { from_organization: 'org-1', to_organization: 'org-2' } });
    const m = await open();

    await m.select(m.host.querySelector('#workspace-organization'), 'org-2');
    await m.flush();
    const losing = document.querySelector('[data-move-losing]');
    expect(losing?.textContent).toContain('Reach it through Acme only');
    expect(losing?.textContent).toContain('Ada · ada@example.org (admin of Acme)');
    expect(losing?.textContent).toContain('No mail is sent');
    const boxes = [...document.querySelectorAll('[data-move-keep]')] as HTMLInputElement[];
    expect(boxes.map((b) => [b.dataset.moveKeep, b.checked])).toEqual([
      ['u-1', true],
      ['u-2', true],
    ]);

    await m.click(boxes[0]);
    await m.click(document.querySelector('[data-move-confirm]'));
    await m.flush();
    expect(move.moveWorkspace).toHaveBeenCalledWith('ws-1', 'org-2', ['u-2']);
  });

  it('disables Confirm on a blocker, and says why', async () => {
    useWorkspaceStore.setState({ workspaces: [{ ...WORKSPACE, organizationId: 'org-1' }], currentWorkspaceId: 'ws-1' });
    orgs.state.organizations[0].currentUserRole = 'admin';
    orgs.state.organizations[1].currentUserRole = 'admin';
    move.fetchMovePlan.mockResolvedValue({
      ok: false,
      reason: 'organization_not_ready',
      message: 'This organization is not set up yet',
    });
    const m = await open();

    await m.select(m.host.querySelector('#workspace-organization'), 'org-2');
    await m.flush();
    expect(document.querySelector('[data-move-blocker]')?.textContent).toContain('not set up yet');
    expect((document.querySelector('[data-move-confirm]') as HTMLButtonElement).disabled).toBe(true);
    expect(document.querySelector('[data-move-section]')).toBeNull();
    expect(move.moveWorkspace).not.toHaveBeenCalled();
  });

  it('keeps the confirmation open with the reason when the move is refused', async () => {
    useWorkspaceStore.setState({ workspaces: [{ ...WORKSPACE, organizationId: 'org-1' }], currentWorkspaceId: 'ws-1' });
    orgs.state.organizations[0].currentUserRole = 'admin';
    orgs.state.organizations[1].currentUserRole = 'admin';
    move.fetchMovePlan.mockResolvedValue({ ok: true, value: plan() });
    move.moveWorkspace.mockResolvedValue({ ok: false, reason: 'move_failed', message: 'Nothing was changed' });
    const m = await open();

    await m.select(m.host.querySelector('#workspace-organization'), 'org-2');
    await m.flush();
    await m.click(document.querySelector('[data-move-confirm]'));
    await m.flush();
    expect(document.querySelector('[data-move-error]')?.textContent).toContain('Nothing was changed');
    expect(document.querySelector('[data-move-plan]')).not.toBeNull();
    expect(orgs.state.fetchOrganizations).not.toHaveBeenCalled();
  });

  it('says there are unsaved changes, as Organization › General, and discards them', async () => {
    const m = await open();
    expect(m.host.querySelector('.org-settings-general-draft')).toBeNull();
    // Save changes is Organization › General's button: disabled (faded) until something changes.
    const save = m.host.querySelector<HTMLButtonElement>('button.org-settings-primary-button')!;
    expect(save.disabled).toBe(true);

    const name = m.host.querySelector<HTMLInputElement>('#workspace-name')!;
    await m.type(name, 'Alpha Prime');
    const draft = m.host.querySelector('.org-settings-general-draft[role="status"]');
    expect(draft?.querySelector('.org-settings-general-draft-text')?.textContent).toBe('Unsaved changes.');
    expect(save.disabled).toBe(false);

    await m.click(draft!.querySelector('button.org-settings-general-draft-discard'));
    expect(m.host.querySelector<HTMLInputElement>('#workspace-name')!.value).toBe('Alpha');
    expect(m.host.querySelector('.org-settings-general-draft')).toBeNull();
  });
});

describe('Workspace › General saves the wallpaper with the page', () => {
  it('shows no wallpaper buttons of its own: the page Save commits it, Discard drops it', async () => {
    const m = await open();
    const { act } = await import('react');
    await act(async () => wallpaper.props?.onDirtyChange?.(true));
    expect(m.host.querySelector('.org-settings-general-draft')?.textContent).toContain('Unsaved changes.');
    const save = [...m.host.querySelectorAll('button')].find((b) => b.textContent?.includes('Save changes'))!;
    expect(save.disabled).toBe(false);
    await m.click(save);
    await m.flush();
    expect(wallpaper.save).toHaveBeenCalledTimes(1);

    await m.click(m.host.querySelector('button.org-settings-general-draft-discard'));
    expect(wallpaper.discard).toHaveBeenCalledTimes(1);
  });
});

describe('Workspace › General keeps unsaved edits, as Organization › General', () => {
  it('a return finds them, and the wallpaper editor is told where to keep its own', async () => {
    let m = await open();
    await m.type(m.host.querySelector('#workspace-name'), 'Alpha Prime');
    await m.unmount();
    mounted = null;

    m = await open();
    expect(m.host.querySelector<HTMLInputElement>('#workspace-name')!.value).toBe('Alpha Prime');
    expect(m.host.querySelector('.org-settings-general-draft')?.textContent).toContain('Unsaved changes.');
    expect((wallpaper.props as { keepAs?: unknown } | null)?.keepAs).toEqual({
      scope: 'workspace:ws-1',
      page: 'general',
      detail: 'wallpaper',
    });
  });
});

describe('Workspace › General › Language (#2186)', () => {
  const select = () => mounted!.host.querySelector<HTMLSelectElement>('#workspace-language')!;
  const save = () => mounted!.host.querySelector<HTMLButtonElement>('button.org-settings-primary-button')!;
  let patches: Record<string, unknown>[] = [];
  let reload: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    patches = [];
    reload = vi.spyOn(navigation, 'reload').mockImplementation(() => undefined);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: string, init: RequestInit = {}) => {
        if (init.method === 'PATCH') patches.push(JSON.parse(String(init.body)) as Record<string, unknown>);
        return Response.json({});
      })
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    reload.mockRestore();
  });

  it('offers Not set, then every language, Not set being the default', async () => {
    await open();
    expect([...select().options].map((o) => [o.value, o.textContent])).toEqual([['', 'Not set'], ...CATALOG_LANGUAGES.map(({ code, name }) => [code, name])]);
    expect(select().value).toBe('');
    expect(select().disabled).toBe(false);
  });

  it('shows the language the workspace holds', async () => {
    useWorkspaceStore.setState({ workspaces: [{ ...WORKSPACE, language: 'fr' }], currentWorkspaceId: 'ws-1' });
    await open();
    expect(select().value).toBe('fr');
  });

  it('saves a language, then reloads the page so every label is in it', async () => {
    await open();
    await mounted!.select(select(), 'fr');
    expect(save().disabled).toBe(false);
    await mounted!.click(save());
    await mounted!.flush();
    expect(patches.at(-1)).toMatchObject({ language: 'fr' });
    expect(useWorkspaceStore.getState().workspaces[0].language).toBe('fr');
    expect(reload).toHaveBeenCalledTimes(1);
    expect(document.cookie).toMatch(/nexus-language-saved=\d+/);
  });

  it('clears it with Not set (an empty string), and reloads', async () => {
    useWorkspaceStore.setState({ workspaces: [{ ...WORKSPACE, language: 'fr' }], currentWorkspaceId: 'ws-1' });
    await open();
    await mounted!.select(select(), '');
    await mounted!.click(save());
    await mounted!.flush();
    expect(patches.at(-1)).toMatchObject({ language: '' });
    expect(useWorkspaceStore.getState().workspaces[0].language).toBeUndefined();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('sends no language, and does not reload, when only another field changed', async () => {
    await open();
    await mounted!.type(mounted!.host.querySelector('#workspace-name'), 'Alpha Prime');
    await mounted!.click(save());
    await mounted!.flush();
    expect(patches.at(-1)).not.toHaveProperty('language');
    expect(reload).not.toHaveBeenCalled();
  });

  it('is read-only for who cannot edit the workspace', async () => {
    useWorkspaceStore.setState({ workspaces: [{ ...WORKSPACE, currentUserRole: 'member' }], currentWorkspaceId: 'ws-1' });
    await open();
    expect(select().disabled).toBe(true);
  });
});
