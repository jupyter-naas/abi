import { describe, expect, it } from 'vitest';

import {
  FEATURE_KEYS,
  getFeatureForWorkspacePath,
  getGatingFeatureForWorkspacePath,
  getFirstAllowedWorkspacePath,
  getWorkspaceHomePath,
  getWorkspaceSwitchPath,
  isWorkspacePathAllowed,
  mergeFeatureFlags,
  pathNeedsAgentCatalog,
  pathNeedsGraphExport,
  type WorkspaceFeatureFlags,
} from './feature-access';

describe('mergeFeatureFlags', () => {
  it('keeps member defaults', () => {
    const flags = mergeFeatureFlags('member');

    expect(flags.maps).toBe(true);
    expect(flags.chat).toBe(true);
    expect(flags.files).toBe(true);
    expect(flags.datasets).toBe(true);
    expect(flags.vectors).toBe(true);
    expect(mergeFeatureFlags('viewer').vectors).toBe(true);
    expect(mergeFeatureFlags('member', { vectors: false }).vectors).toBe(false);
    expect(flags.slides).toBe(true);
    expect(flags.documents).toBe(true);
    expect(flags.agents).toBe(false);
    expect(flags.apps).toBe(false);
    expect(flags.marketplace).toBe(false);
    expect(flags.search).toBe(false);
    expect(flags.ontology).toBe(false);
    expect(flags.graph).toBe(false);
    expect(flags.settings).toBe(false);
  });

  it('can enable apps and marketplace independently', () => {
    const flags = mergeFeatureFlags('member', { apps: true, marketplace: true });

    expect(flags.apps).toBe(true);
    expect(flags.marketplace).toBe(true);
    expect(flags.agents).toBe(false);
  });

  it('applies workspace overrides', () => {
    const flags = mergeFeatureFlags('member', { search: true, chat: false });

    expect(flags.chat).toBe(false);
    expect(flags.files).toBe(true);
    expect(flags.search).toBe(true);
  });

  it('ignores a stored flag of a retired feature (Workspace Tasks)', () => {
    const stored = JSON.parse('{"tasks": true, "chat": false}') as WorkspaceFeatureFlags;
    const flags = mergeFeatureFlags('owner', stored);

    expect(FEATURE_KEYS as string[]).not.toContain('tasks');
    expect(Object.keys(flags)).not.toContain('tasks');
    expect(flags.chat).toBe(false);
    expect(flags.files).toBe(true);
    expect(getFeatureForWorkspacePath('/workspace/ws1/tasks')).toBe(null);
  });
});

describe('getFeatureForWorkspacePath', () => {
  it('maps workspace paths to features', () => {
    expect(getFeatureForWorkspacePath('/workspace/ws1/maps')).toBe('maps');
    expect(getFeatureForWorkspacePath('/workspace/ws1/maps?layer=iss')).toBe('maps');
    expect(getFeatureForWorkspacePath('/workspace/ws1/chat')).toBe('chat');
    expect(getFeatureForWorkspacePath('/workspace/ws1/search')).toBe('search');
    expect(getFeatureForWorkspacePath('/workspace/ws1/ontology')).toBe('ontology');
    expect(getFeatureForWorkspacePath('/workspace/ws1/graph')).toBe('graph');
    expect(getFeatureForWorkspacePath('/workspace/ws1/datasets')).toBe('datasets');
    expect(getFeatureForWorkspacePath('/workspace/ws1/datasets/clockify/hours')).toBe(
      'datasets',
    );
    expect(getFeatureForWorkspacePath('/workspace/ws1/vectors')).toBe('vectors');
    expect(getFeatureForWorkspacePath('/workspace/ws1/vectors/notes?tab=search')).toBe('vectors');
    expect(getFeatureForWorkspacePath('/workspace/ws1/settings/agents')).toBe('agents');
    expect(getFeatureForWorkspacePath('/workspace/ws1/settings/general')).toBe('settings.workspace');
    expect(getFeatureForWorkspacePath('/workspace/ws1/organization')).toBe('settings.organization');
    expect(getFeatureForWorkspacePath('/workspace/ws1/organization/billing')).toBe('settings.organization');
    expect(getFeatureForWorkspacePath('/workspace/ws1/apps')).toBe('apps');
    expect(getGatingFeatureForWorkspacePath('/workspace/ws1/apps')).toBe(null);
    expect(getGatingFeatureForWorkspacePath('/workspace/ws1/apps?open=x')).toBe(null);
    expect(getGatingFeatureForWorkspacePath('/workspace/ws1/apps/p/my-app')).toBe('apps');
    expect(getGatingFeatureForWorkspacePath('/workspace/ws1/chat')).toBe('chat');
    // Roles & permissions is IAM's to open (GET /access), not a feature's: a member
    // holding only iam:ListPolicies there opens it without the settings feature.
    expect(getGatingFeatureForWorkspacePath('/workspace/ws1/settings/permissions')).toBe(null);
    // The settings layout decides every settings page (role, then IAM).
    expect(getGatingFeatureForWorkspacePath('/workspace/ws1/settings/general')).toBe(null);
    expect(getFeatureForWorkspacePath('/workspace/ws1/marketplace')).toBe('marketplace');
    expect(getFeatureForWorkspacePath('/workspace/ws1/help')).toBe('settings');
    expect(getGatingFeatureForWorkspacePath('/workspace/ws1/help')).toBe(null);
  });

  it('opens Help to a member holding only chat and files', () => {
    const onlyChatAndFiles = Object.fromEntries(
      FEATURE_KEYS.map((feature) => [feature, feature === 'chat' || feature === 'files']),
    );
    const member = { role: 'member', workspaceFlags: onlyChatAndFiles };
    expect(isWorkspacePathAllowed({ pathname: '/workspace/ws1/help', ...member })).toBe(true);
    expect(isWorkspacePathAllowed({ pathname: '/org/acme/workspace/ws1/help', ...member })).toBe(true);
    expect(isWorkspacePathAllowed({ pathname: '/workspace/ws1/settings', ...member })).toBe(true);
    expect(isWorkspacePathAllowed({ pathname: '/workspace/ws1/organization', ...member })).toBe(false);
    // The Apps page lists the module apps the caller may open; app projects need "apps".
    expect(isWorkspacePathAllowed({ pathname: '/workspace/ws1/apps', ...member })).toBe(true);
    expect(isWorkspacePathAllowed({ pathname: '/workspace/ws1/apps/p/my-app', ...member })).toBe(false);
    expect(
      getWorkspaceSwitchPath({ pathname: '/workspace/ws1/help', targetWorkspaceId: 'ws2', ...member }),
    ).toBe('/workspace/ws2/help');
  });

  it('supports org-scoped rewritten routes', () => {
    expect(getFeatureForWorkspacePath('/org/acme/workspace/ws1/chat')).toBe('chat');
    expect(getFeatureForWorkspacePath('/org/acme/workspace/ws1/lab')).toBe('code');
  });

  it('maps code, ide, and retired lab paths to the code feature', () => {
    expect(getFeatureForWorkspacePath('/workspace/ws1/code')).toBe('code');
    expect(getFeatureForWorkspacePath('/workspace/ws1/code/workspaces')).toBe('code');
    expect(getFeatureForWorkspacePath('/workspace/ws1/ide')).toBe('code');
    expect(getFeatureForWorkspacePath('/workspace/ws1/lab')).toBe('code');
  });

  it('maps slides paths to the slides feature', () => {
    expect(getFeatureForWorkspacePath('/workspace/ws1/slides')).toBe('slides');
    expect(getFeatureForWorkspacePath('/workspace/ws1/slides/new')).toBe('slides');
    expect(mergeFeatureFlags('owner').slides).toBe(true);
    expect(
      isWorkspacePathAllowed({ pathname: '/workspace/ws1/slides', role: 'member' }),
    ).toBe(true);
  });

  it('maps documents paths to the documents feature', () => {
    expect(getFeatureForWorkspacePath('/workspace/ws1/documents')).toBe('documents');
    expect(getFeatureForWorkspacePath('/workspace/ws1/documents/new')).toBe('documents');
    expect(mergeFeatureFlags('owner').documents).toBe(true);
    expect(
      isWorkspacePathAllowed({ pathname: '/workspace/ws1/documents', role: 'member' }),
    ).toBe(true);
  });
});

describe('feature guards', () => {
  it('keeps code off by default and opt-in via flags', () => {
    expect(mergeFeatureFlags('owner').code).toBe(false);
    expect(mergeFeatureFlags('member').code).toBe(false);
    expect(mergeFeatureFlags('owner', { code: true }).code).toBe(true);
    expect(
      isWorkspacePathAllowed({ pathname: '/workspace/ws1/code', role: 'owner' }),
    ).toBe(false);
    expect(
      isWorkspacePathAllowed({
        pathname: '/workspace/ws1/code',
        role: 'owner',
        workspaceFlags: { code: true },
      }),
    ).toBe(true);
  });

  it('keeps agent sessions off by default and on where the workspace offers them', () => {
    expect(getFeatureForWorkspacePath('/workspace/ws1/agent-sessions')).toBe('agent_session');
    expect(getFeatureForWorkspacePath('/workspace/ws1/agent-sessions/new')).toBe('agent_session');
    expect(getFeatureForWorkspacePath('/workspace/ws1/agent-sessions/s-1')).toBe('agent_session');
    expect(FEATURE_KEYS).toContain('agent_session');
    for (const role of ['owner', 'admin', 'member', 'viewer']) {
      expect(mergeFeatureFlags(role).agent_session).toBe(false);
      expect(isWorkspacePathAllowed({ pathname: '/workspace/ws1/agent-sessions/s-1', role })).toBe(false);
    }
    expect(
      isWorkspacePathAllowed({
        pathname: '/workspace/ws1/agent-sessions/s-1',
        role: 'member',
        workspaceFlags: { agent_session: true },
      }),
    ).toBe(true);
    expect(
      isWorkspacePathAllowed({
        pathname: '/workspace/ws1/agent-sessions',
        role: 'owner',
        workspaceFlags: { agent_session: false },
      }),
    ).toBe(false);
  });

  it('keeps Work off by default and on where the workspace offers it', () => {
    expect(getFeatureForWorkspacePath('/workspace/ws1/work')).toBe('work');
    expect(getFeatureForWorkspacePath('/workspace/ws1/work/tasks/12')).toBe('work');
    expect(getFeatureForWorkspacePath('/workspace/ws1/work/projects')).toBe('work');
    expect(getFeatureForWorkspacePath('/workspace/ws1/work/workflows/3')).toBe('work');
    // The retired Tasks board has no key: Work does not take its path.
    expect(getFeatureForWorkspacePath('/workspace/ws1/tasks')).toBeNull();
    expect(FEATURE_KEYS).toContain('work');
    for (const role of ['owner', 'admin', 'member', 'viewer']) {
      expect(mergeFeatureFlags(role).work).toBe(false);
      expect(isWorkspacePathAllowed({ pathname: '/workspace/ws1/work', role })).toBe(false);
      expect(isWorkspacePathAllowed({ pathname: '/workspace/ws1/work/projects', role })).toBe(false);
    }
    for (const role of ['admin', 'member', 'viewer']) {
      expect(
        isWorkspacePathAllowed({ pathname: '/workspace/ws1/work/tasks/12', role, workspaceFlags: { work: true } }),
      ).toBe(true);
    }
    expect(
      isWorkspacePathAllowed({ pathname: '/workspace/ws1/work', role: 'owner', workspaceFlags: { work: false } }),
    ).toBe(false);
  });

  it('blocks disabled routes', () => {
    expect(
      isWorkspacePathAllowed({
        pathname: '/workspace/ws1/chat',
        role: 'member',
      }),
    ).toBe(true);
    expect(
      isWorkspacePathAllowed({
        pathname: '/workspace/ws1/graph',
        role: 'member',
      }),
    ).toBe(false);
  });
});

describe('getFirstAllowedWorkspacePath', () => {
  it('returns first enabled route', () => {
    expect(
      getFirstAllowedWorkspacePath({
        workspaceId: 'ws1',
        role: 'member',
      }),
    ).toBe('/workspace/ws1/chat');
  });
});

describe('a workspace without chat', () => {
  // A reload, a sign-in or "/" used to land on /chat, then on "Feature not available".
  const noChat = { chat: false, maps: false, files: false, datasets: false, vectors: false, skills: false, slides: false, documents: false, sheets: false };

  it('falls back to its Home when no feature is offered', () => {
    expect(getFirstAllowedWorkspacePath({ workspaceId: 'ws-1', role: 'member', workspaceFlags: noChat })).toBe(
      '/workspace/ws-1/home',
    );
  });

  it('can always open its Home', () => {
    expect(isWorkspacePathAllowed({ pathname: '/workspace/ws-1/home', role: 'member', workspaceFlags: noChat })).toBe(true);
  });
});

describe('getWorkspaceHomePath', () => {
  it('lands on the workspace home, which no feature flag hides', () => {
    expect(getWorkspaceHomePath('ws-other')).toBe('/workspace/ws-other/home');
    expect(isWorkspacePathAllowed({ pathname: '/workspace/ws-other/home', role: 'member', workspaceFlags: {} })).toBe(true);
  });
});

describe('getWorkspaceSwitchPath', () => {
  it('stays on the same section', () => {
    expect(
      getWorkspaceSwitchPath({
        pathname: '/workspace/ws-next-gen/apps',
        targetWorkspaceId: 'ws-other',
        role: 'owner',
      }),
    ).toBe('/workspace/ws-other/apps');
    expect(
      getWorkspaceSwitchPath({
        pathname: '/workspace/ws-next-gen/apps?open=fm-slides',
        targetWorkspaceId: 'ws-other',
        role: 'owner',
      }),
    ).toBe('/workspace/ws-other/apps');
    expect(
      getWorkspaceSwitchPath({
        pathname: '/workspace/ws-next-gen/chat/conv-42',
        targetWorkspaceId: 'ws-other',
        role: 'owner',
      }),
    ).toBe('/workspace/ws-other/chat');
    expect(
      getWorkspaceSwitchPath({
        pathname: '/workspace/ws-next-gen/maps?layer=iss',
        targetWorkspaceId: 'ws-other',
        role: 'owner',
      }),
    ).toBe('/workspace/ws-other/maps');
  });

  it('sends retired lab routes to code when the target has code', () => {
    expect(
      getWorkspaceSwitchPath({
        pathname: '/workspace/ws-next-gen/lab',
        targetWorkspaceId: 'ws-other',
        role: 'owner',
        workspaceFlags: { code: true },
      }),
    ).toBe('/workspace/ws-other/code');
  });

  it('falls back when the target workspace lacks the section', () => {
    expect(
      getWorkspaceSwitchPath({
        pathname: '/workspace/ws-next-gen/marketplace',
        targetWorkspaceId: 'ws-member',
        role: 'member',
      }),
    ).toBe('/workspace/ws-member/chat');
  });

  it('preserves admin routes that are not feature-gated', () => {
    expect(
      getWorkspaceSwitchPath({
        pathname: '/workspace/ws-next-gen/admin/events',
        targetWorkspaceId: 'ws-other',
        role: 'owner',
      }),
    ).toBe('/workspace/ws-other/admin/events');
  });

  it('works with org-scoped rewritten paths', () => {
    expect(
      getWorkspaceSwitchPath({
        pathname: '/org/acme/workspace/ws-next-gen/apps',
        targetWorkspaceId: 'ws-other',
        role: 'owner',
      }),
    ).toBe('/workspace/ws-other/apps');
  });
});

describe('pathNeedsAgentCatalog', () => {
  it('is true on chat and agent settings', () => {
    expect(pathNeedsAgentCatalog('/workspace/ws1/chat')).toBe(true);
    expect(pathNeedsAgentCatalog('/workspace/ws1/chat/conv-1')).toBe(true);
    expect(pathNeedsAgentCatalog('/workspace/ws1/settings/agents')).toBe(true);
    expect(pathNeedsAgentCatalog('/workspace/ws1/lab')).toBe(false);
    expect(pathNeedsAgentCatalog('/workspace/ws1/slides')).toBe(true);
    expect(pathNeedsAgentCatalog('/workspace/ws1/documents/untitled-1')).toBe(true);
  });

  it('is false on apps and other sections', () => {
    expect(pathNeedsAgentCatalog('/workspace/ws1/apps')).toBe(false);
    expect(pathNeedsAgentCatalog('/workspace/ws1/files')).toBe(false);
    expect(pathNeedsAgentCatalog('/workspace/ws1/settings/general')).toBe(false);
  });
});

describe('pathNeedsGraphExport', () => {
  it('is true only on graph routes', () => {
    expect(pathNeedsGraphExport('/workspace/ws1/graph/explorer')).toBe(true);
    expect(pathNeedsGraphExport('/workspace/ws1/apps')).toBe(false);
  });
});
