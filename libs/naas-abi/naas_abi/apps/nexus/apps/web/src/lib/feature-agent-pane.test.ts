import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Agent } from '@/stores/agents';
import { useAgentsStore } from '@/stores/agents';
import { useFeaturePaneStore } from '@/stores/feature-pane';
import { useWorkspaceStore } from '@/stores/workspace';

import {
  bindFeaturePaneAgent,
  currentWorkspaceAgents,
  openFeatureAgentPane,
  paneSendRefusal,
  rebindPaneToCurrentWorkspace,
} from './feature-agent-pane';

const DEFAULT_ID = 'agent-default';
const ABI_ID = 'agent-abi';
const APPS_ID = 'agent-apps';
const SLIDES_ID = 'agent-slides';
const CUAS_ID = 'agent-cuas';

const WS_A = 'ws-a';
const WS_B = 'ws-b';
const B_DEFAULT_ID = 'agent-b-default';
const B_ABI_ID = 'agent-b-abi';

function seedAgents(withApps = true, withDefault = true): void {
  useAgentsStore.setState({
    agentsWorkspaceId: WS_A,
    agents: [
      {
        id: DEFAULT_ID,
        name: 'Bob',
        class_name: 'bob.agents.BobAgent/BobAgent',
        isDefault: withDefault,
      } as Agent,
      {
        id: ABI_ID,
        name: 'Abi',
        class_name: 'naas_abi.agents.AbiAgent/AbiAgent',
        isDefault: false,
      } as Agent,
      {
        id: SLIDES_ID,
        name: 'Slides',
        class_name: 'naas_abi.agents.SlidesAgent/SlidesAgent',
        isDefault: false,
      } as Agent,
      ...(withApps
        ? [
            {
              id: APPS_ID,
              name: 'Apps',
              class_name: 'naas_abi.agents.AppsAgent/AppsAgent',
              isDefault: false,
            } as Agent,
          ]
        : []),
      {
        id: CUAS_ID,
        name: 'Counter-UAS',
        class_name: 'operations.counter_uas.agents.CounterUASAgent/CounterUASAgent',
        isDefault: false,
      } as Agent,
    ],
  });
}

/** Workspace B's roster, as the agents sync answers it after a switch. */
function seedWorkspaceBAgents(): void {
  useAgentsStore.setState({
    agentsWorkspaceId: WS_B,
    agents: [
      {
        id: B_DEFAULT_ID,
        name: 'Zen',
        class_name: 'zen.agents.ZenAgent/ZenAgent',
        isDefault: true,
      } as Agent,
      {
        id: B_ABI_ID,
        name: 'Abi',
        class_name: 'naas_abi.agents.AbiAgent/AbiAgent',
        isDefault: false,
      } as Agent,
    ],
  });
}

beforeEach(() => {
  seedAgents();
  useWorkspaceStore.setState({
    currentWorkspaceId: WS_A,
    paneOpenTabIds: [],
    contextPanelOpen: false,
    paneAgent: '',
    paneAgentExplicitlySelected: false,
    paneConversationId: null,
    conversations: [],
  });
});

describe('bindFeaturePaneAgent', () => {
  it('binds the Apps agent on the Apps section', () => {
    expect(bindFeaturePaneAgent('apps')).toBe(APPS_ID);
    expect(useWorkspaceStore.getState().paneAgent).toBe(APPS_ID);
  });

  it('binds the workspace default when Apps is not on the roster', () => {
    seedAgents(false);
    bindFeaturePaneAgent('apps');
    expect(useWorkspaceStore.getState().paneAgent).toBe(DEFAULT_ID);
  });

  it('binds the workspace default on Home, not Abi', () => {
    bindFeaturePaneAgent(null);
    expect(useWorkspaceStore.getState().paneAgent).toBe(DEFAULT_ID);
  });

  it('binds Abi on Home and Chat when the workspace has no default', () => {
    seedAgents(true, false);
    bindFeaturePaneAgent(null);
    expect(useWorkspaceStore.getState().paneAgent).toBe(ABI_ID);
    bindFeaturePaneAgent('chat');
    expect(useWorkspaceStore.getState().paneAgent).toBe(ABI_ID);
  });

  it('puts an auto-bound pane back on the default on Chat', () => {
    bindFeaturePaneAgent('apps');
    bindFeaturePaneAgent('chat');
    expect(useWorkspaceStore.getState().paneAgent).toBe(DEFAULT_ID);
  });

  it('keeps an explicit picker choice when nothing is open', () => {
    useWorkspaceStore.getState().setPaneAgent(DEFAULT_ID, true);
    bindFeaturePaneAgent('apps');
    expect(useWorkspaceStore.getState().paneAgent).toBe(DEFAULT_ID);
    expect(useWorkspaceStore.getState().paneAgentExplicitlySelected).toBe(true);
  });

  it('overrides an explicit choice when an item is open', () => {
    useWorkspaceStore.getState().setPaneAgent(DEFAULT_ID, true);
    bindFeaturePaneAgent('apps', { force: true });
    expect(useWorkspaceStore.getState().paneAgent).toBe(APPS_ID);
  });

  it('replaces an explicit choice that left the roster', () => {
    useWorkspaceStore.getState().setPaneAgent('agent-from-another-workspace', true);
    bindFeaturePaneAgent('apps');
    expect(useWorkspaceStore.getState().paneAgent).toBe(APPS_ID);
  });

  it('binds a manifest agent when the app declares one', () => {
    bindFeaturePaneAgent('apps', {
      force: true,
      appAgentRef: 'operations.counter_uas CounterUASAgent',
    });
    expect(useWorkspaceStore.getState().paneAgent).toBe(CUAS_ID);
  });
});

describe('openFeatureAgentPane', () => {
  it('opens the pane and binds the feature agent', () => {
    openFeatureAgentPane('apps');
    const ws = useWorkspaceStore.getState();
    expect(ws.contextPanelOpen).toBe(true);
    expect(ws.paneAgent).toBe(APPS_ID);
  });

  it('starts a blank thread and drops the picker choice on freshChat', () => {
    useWorkspaceStore.setState({ paneConversationId: 'conv-1' });
    useWorkspaceStore.getState().setPaneAgent(DEFAULT_ID, true);
    openFeatureAgentPane('apps', { freshChat: true });
    const ws = useWorkspaceStore.getState();
    expect(ws.paneConversationId).toBeNull();
    expect(ws.paneAgentExplicitlySelected).toBe(false);
    expect(ws.paneAgent).toBe(APPS_ID);
  });

  it('forces the feature agent when a resource is open', () => {
    useWorkspaceStore.getState().setPaneAgent(DEFAULT_ID, true);
    openFeatureAgentPane('apps', { resourceId: 'acme.module:wsr' });
    expect(useWorkspaceStore.getState().paneAgent).toBe(APPS_ID);
  });
});

// #1967: after a workspace switch the pane bound, and sent with, an agent of the
// previous workspace.
describe('pane across a workspace switch', () => {
  it('does not bind from a roster still held for another workspace', () => {
    useWorkspaceStore.setState({ currentWorkspaceId: WS_B });
    expect(currentWorkspaceAgents()).toEqual([]);
    expect(bindFeaturePaneAgent('chat')).toBeNull();
    expect(useWorkspaceStore.getState().paneAgent).toBe('');
  });

  it("binds the new workspace's default when the pane reopens", () => {
    useWorkspaceStore.getState().setPaneAgent(ABI_ID, true);
    useWorkspaceStore.setState({ contextPanelOpen: true });

    useWorkspaceStore.getState().setCurrentWorkspace(WS_B);
    expect(useWorkspaceStore.getState().contextPanelOpen).toBe(false);
    // The roster of A is still held until B's arrives: nothing binds from it.
    expect(openFeatureAgentPane('chat')).toBeNull();
    expect(useWorkspaceStore.getState().paneAgent).toBe('');

    seedWorkspaceBAgents();
    expect(bindFeaturePaneAgent('chat')).toBe(B_DEFAULT_ID);
    expect(useWorkspaceStore.getState().paneAgent).toBe(B_DEFAULT_ID);
  });

  it('binds Abi of the new workspace when it has no default', () => {
    useWorkspaceStore.getState().setCurrentWorkspace(WS_B);
    seedWorkspaceBAgents();
    useAgentsStore.setState((s) => ({
      agents: s.agents.map((a) => ({ ...a, isDefault: false })),
    }));
    expect(openFeatureAgentPane('chat')).toBe(B_ABI_ID);
  });
});

describe('paneSendRefusal', () => {
  it('lets a send with an agent of the current workspace go', () => {
    expect(paneSendRefusal(DEFAULT_ID, null)).toBeNull();
  });

  it('lets a send without an agent go: the API picks among the workspace agents', () => {
    expect(paneSendRefusal('', null)).toBeNull();
  });

  it('refuses an agent that is not on the current roster', () => {
    expect(paneSendRefusal('agent-from-another-workspace', null)).toBe(
      'agent-outside-workspace',
    );
  });

  it('refuses any agent while the roster held is another workspace', () => {
    useWorkspaceStore.setState({ currentWorkspaceId: WS_B });
    expect(paneSendRefusal(DEFAULT_ID, null)).toBe('agent-outside-workspace');
  });

  it('refuses a conversation of another workspace', () => {
    useWorkspaceStore.setState({
      currentWorkspaceId: WS_B,
      conversations: [{ id: 'conv-a', workspaceId: WS_A, messages: [] } as never],
    });
    seedWorkspaceBAgents();
    expect(paneSendRefusal(B_DEFAULT_ID, 'conv-a')).toBe('conversation-outside-workspace');
  });

  it('lets a conversation of the current workspace, or not held here, go', () => {
    useWorkspaceStore.setState({
      conversations: [{ id: 'conv-a', workspaceId: WS_A, messages: [] } as never],
    });
    expect(paneSendRefusal(DEFAULT_ID, 'conv-a')).toBeNull();
    expect(paneSendRefusal(DEFAULT_ID, 'conv-unknown')).toBeNull();
  });

  it('refuses without a current workspace', () => {
    useWorkspaceStore.setState({ currentWorkspaceId: null });
    expect(paneSendRefusal(DEFAULT_ID, null)).toBe('no-workspace');
  });
});

describe('rebindPaneToCurrentWorkspace', () => {
  it("drops the other workspace's thread and binds this workspace's agent", () => {
    useWorkspaceStore.setState({
      currentWorkspaceId: WS_B,
      conversations: [
        { id: 'conv-a', workspaceId: WS_A, messages: [] } as never,
        { id: 'conv-b', workspaceId: WS_B, messages: [] } as never,
      ],
      paneConversationId: 'conv-a',
      paneOpenTabIds: ['conv-a', 'conv-b'],
      paneAgent: ABI_ID,
      paneAgentExplicitlySelected: true,
    });
    seedWorkspaceBAgents();

    expect(rebindPaneToCurrentWorkspace('chat')).toBe(B_DEFAULT_ID);

    const ws = useWorkspaceStore.getState();
    expect(ws.paneConversationId).toBeNull();
    expect(ws.paneOpenTabIds).toEqual(['conv-b']);
    expect(ws.paneAgent).toBe(B_DEFAULT_ID);
    expect(ws.paneAgentExplicitlySelected).toBe(false);
  });

  it('clears the agent and loads the roster when the one held is stale', () => {
    const original = useAgentsStore.getState().fetchAgents;
    const fetchAgents = vi.fn(async () => {});
    useAgentsStore.setState({ fetchAgents });
    try {
      useWorkspaceStore.setState({
        currentWorkspaceId: WS_B,
        paneAgent: ABI_ID,
        paneAgentExplicitlySelected: true,
      });

      expect(rebindPaneToCurrentWorkspace('chat')).toBeNull();

      expect(useWorkspaceStore.getState().paneAgent).toBe('');
      expect(fetchAgents).toHaveBeenCalledWith(WS_B);
    } finally {
      useAgentsStore.setState({ fetchAgents: original });
    }
  });
});

describe('useFeaturePaneStore', () => {
  const wsr = { feature: 'apps' as const, kind: 'app', id: 'acme.module:wsr' };
  const docs = { feature: 'apps' as const, kind: 'app', id: 'acme.module:docs' };

  beforeEach(() => useFeaturePaneStore.setState({ resource: null }));

  it('clears only the resource that is still published', () => {
    useFeaturePaneStore.getState().setResource(docs);
    useFeaturePaneStore.getState().clearResource(wsr);
    expect(useFeaturePaneStore.getState().resource).toEqual(docs);

    useFeaturePaneStore.getState().clearResource(docs);
    expect(useFeaturePaneStore.getState().resource).toBeNull();
  });
});
