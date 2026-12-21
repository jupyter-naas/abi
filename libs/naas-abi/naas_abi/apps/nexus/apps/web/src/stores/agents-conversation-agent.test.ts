/**
 * An open conversation's composer names the agent that answers it, whichever list loads first
 * (#2115): the conversations (opening restores the conversation's agent) or the agents (the
 * roster picks the workspace default). Before, the roster's pick stayed when it came first,
 * and the composer read "Auto" with the default agent instead of the conversation's.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { agentTriggerLabel } from '@/app/workspace/[workspaceId]/chat/components/chat-agent-selector-utils';
import { forgetAgentsSync, useAgentsStore } from './agents';
import { useAuthStore } from './auth';
import { useWorkspaceStore } from './workspace';

const WS = 'ws-race';
const ROSTER = [
  { id: 'abi', name: 'Abi', is_default: true, created_at: '2026-01-01', updated_at: '2026-01-01' },
  { id: 'coach', name: 'Coach', created_at: '2026-01-01', updated_at: '2026-01-01' },
];
const CONVERSATION = {
  id: 'conv-1',
  workspace_id: WS,
  title: 'Quarterly plan',
  agent: 'coach',
  messages: [],
  created_at: '2026-01-02',
  updated_at: '2026-01-02',
};

function answer(url: string): Response {
  if (url.includes('/api/agents/sync')) return Response.json(ROSTER);
  if (url.includes('/api/agents/')) return Response.json(ROSTER);
  if (url.includes('/api/chat/conversations/conv-1')) return Response.json(CONVERSATION);
  if (url.includes('/api/chat/conversations')) return Response.json([CONVERSATION]);
  return new Response('{}', { status: 404 });
}

beforeEach(() => {
  useAuthStore.setState({
    csrfToken: 'csrf-1',
    isAuthenticated: true,
    view: null,
    user: { id: '1', email: 'test@example.test', name: 'Test', createdAt: new Date() },
  });
  vi.stubGlobal('document', { cookie: '' });
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => answer(String(input))));
  forgetAgentsSync();
  useAgentsStore.setState({ agents: [], agentsWorkspaceId: null, lastFetchedAt: {} });
  useWorkspaceStore.setState({
    currentWorkspaceId: WS,
    conversations: [],
    activeConversationId: null,
    selectedAgent: '',
    agentExplicitlySelected: false,
  });
});
afterEach(() => vi.unstubAllGlobals());

/** The person opens /chat/conv-1 (the chat page's first effect). */
const openConversation = () => useWorkspaceStore.getState().setActiveConversation('conv-1');
const loadAgents = () => useAgentsStore.getState().fetchAgents(WS, true);
const loadConversations = () => useWorkspaceStore.getState().syncWorkspaceConversations(WS);

function composer() {
  const ws = useWorkspaceStore.getState();
  const agent = useAgentsStore.getState().agents.find((a) => a.id === ws.selectedAgent);
  return {
    agent: ws.selectedAgent,
    auto: !ws.agentExplicitlySelected,
    label: agentTriggerLabel({
      isPane: false,
      autoMode: !ws.agentExplicitlySelected,
      inConversation: Boolean(ws.activeConversationId),
      agentName: agent?.name,
      labels: { auto: 'Auto', agent: 'Agent' },
    }),
  };
}

const CONVERSATION_AGENT = { agent: 'coach', auto: false, label: 'Coach' };

describe("the composer's agent on an open conversation (#2115)", () => {
  it('conversations first, then agents', async () => {
    await loadConversations();
    openConversation();
    await loadAgents();
    expect(composer()).toEqual(CONVERSATION_AGENT);
  });

  it('agents first, then conversations', async () => {
    openConversation();
    await loadAgents();
    // The roster picked the workspace default: the conversation was not listed yet.
    expect(useWorkspaceStore.getState().selectedAgent).toBe('abi');
    await loadConversations();
    expect(composer()).toEqual(CONVERSATION_AGENT);
  });

  it('agents first, then the conversation read on its own', async () => {
    openConversation();
    await loadAgents();
    await useWorkspaceStore.getState().loadConversationMessages('conv-1');
    expect(composer()).toEqual(CONVERSATION_AGENT);
  });

  it('keeps an agent the person picked before the conversation was listed', async () => {
    openConversation();
    await loadAgents();
    useWorkspaceStore.getState().setSelectedAgent('abi', true);
    await loadConversations();
    expect(composer()).toEqual({ agent: 'abi', auto: false, label: 'Abi' });
  });

  it('a later read of a listed conversation does not undo Auto', async () => {
    await loadConversations();
    openConversation();
    await loadAgents();
    // The person turns Auto back on in this conversation.
    useWorkspaceStore.getState().setSelectedAgent('abi', false);
    await loadConversations();
    await useWorkspaceStore.getState().loadConversationMessages('conv-1');
    expect(composer().auto).toBe(true);
  });
});
