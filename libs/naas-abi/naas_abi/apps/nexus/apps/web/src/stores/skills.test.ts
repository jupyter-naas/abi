// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fakeApi, freshFeatureCache } from '@/lib/feature-list-cache.testkit';
import { useSkillsStore } from './skills';
import { useWorkspaceStore, type Workspace } from './workspace';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

let api: { calls: string[] };
let refuse = false;
const skill = { id: 's-1', workspace_id: 'ws-1', user_id: 'one', name: 'Plan', slug: 'plan', prompt: 'p', scope: 'user', enabled: true };
const lists = () => api.calls.filter((call) => call.startsWith('GET /api/skills/'));
const skills = (ws: string) => useSkillsStore.getState().skillsByWorkspace[ws];

const workspace = (skillsOn: boolean | undefined): Workspace =>
  ({
    id: 'ws-1',
    name: 'One',
    slug: 'one',
    currentUserRole: 'member',
    featureFlags: skillsOn === undefined ? undefined : { skills: skillsOn },
  }) as Workspace;

beforeEach(() => {
  refuse = false;
  api = fakeApi(({ path }) =>
    path === '/api/skills/'
      ? refuse
        ? Response.json({ detail: 'This feature is not available to you in this workspace' }, { status: 403 })
        : Response.json([skill])
      : undefined,
  );
  freshFeatureCache();
  useSkillsStore.setState({ skillsByWorkspace: {}, lastFetchedAt: {} });
  useWorkspaceStore.setState({ workspaces: [] });
});

describe('the skills list', () => {
  it('is not asked for when the user does not have Skills in the workspace', async () => {
    useWorkspaceStore.setState({ workspaces: [workspace(false)] });
    await useSkillsStore.getState().fetchSkills('ws-1');
    await useSkillsStore.getState().fetchSkills('ws-1', true);
    expect(lists()).toEqual([]);
    expect(skills('ws-1')).toEqual([]);
  });

  it('is asked for once per cache lifetime when the user has Skills', async () => {
    useWorkspaceStore.setState({ workspaces: [workspace(true)] });
    await useSkillsStore.getState().fetchSkills('ws-1');
    await useSkillsStore.getState().fetchSkills('ws-1');
    expect(lists()).toHaveLength(1);
    expect(skills('ws-1').map((s) => s.slug)).toEqual(['plan']);
  });

  it('remembers a refusal like an answer: not asked again on the next page', async () => {
    refuse = true;
    await useSkillsStore.getState().fetchSkills('ws-1');
    await useSkillsStore.getState().fetchSkills('ws-1');
    expect(lists()).toHaveLength(1);
    expect(skills('ws-1')).toEqual([]);
  });
});
