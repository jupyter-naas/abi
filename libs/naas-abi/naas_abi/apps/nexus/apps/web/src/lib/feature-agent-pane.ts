import type { FeatureKey } from '@/lib/feature-access';
import { pickAgentByRef } from '@/lib/parse-agent-ref';
import { pickFeaturePaneAgent } from '@/lib/pick-workspace-default-agent';
import { useAgentsStore, type Agent } from '@/stores/agents';
import { useWorkspaceStore } from '@/stores/workspace';

const NO_AGENTS: Agent[] = [];

/** The agents held for the current workspace, or none while the list held is
 * another workspace's (a switch, until the new roster arrives).
 *
 * Binding from that list put the previous workspace's agent in the pane, and
 * the pane then sent with it (#1967).
 */
export function currentWorkspaceAgents(): Agent[] {
  const workspaceId = useWorkspaceStore.getState().currentWorkspaceId;
  const { agents, agentsWorkspaceId } = useAgentsStore.getState();
  return workspaceId && agentsWorkspaceId === workspaceId ? agents : NO_AGENTS;
}

/** Bind the right pane to the agent of a section (the Slides rule, generalized).
 *
 * Picks the feature's office agent when the workspace lists it, else the
 * workspace default (Abi when there is none). Home, Chat, and sections
 * without an agent always get the default. An explicit picker choice
 * survives unless `force`: callers force when an item is open (deck, app,
 * ...) because an agent without the feature's tools burns the turn on
 * transfers.
 */
export function pickPaneAgentForSurface(
  agents: ReturnType<typeof useAgentsStore.getState>['agents'],
  surface: FeatureKey | null,
  appAgentRef?: string | null,
) {
  if (surface === 'apps' && appAgentRef) {
    const appAgent = pickAgentByRef(agents, appAgentRef);
    if (appAgent) return appAgent;
  }
  return pickFeaturePaneAgent(agents, surface);
}

export function bindFeaturePaneAgent(
  surface: FeatureKey | null,
  opts?: { force?: boolean; appAgentRef?: string | null },
): string | null {
  const ws = useWorkspaceStore.getState();
  const agents = currentWorkspaceAgents();
  const target = pickPaneAgentForSurface(agents, surface, opts?.appAgentRef);
  if (!target) return null;
  const currentStillValid = Boolean(
    ws.paneAgent && agents.some((a) => a.id === ws.paneAgent),
  );
  if (opts?.force || !ws.paneAgentExplicitlySelected || !currentStillValid) {
    ws.setPaneAgent(target.id);
  }
  return target.id;
}

/** Open the right pane on a section with its agent bound.
 *
 * `freshChat` starts a blank pane thread and drops the picker choice.
 * `resourceId` (the open deck, app, ...) forces the office agent.
 */
export function openFeatureAgentPane(
  surface: FeatureKey,
  opts?: { freshChat?: boolean; resourceId?: string | null; appAgentRef?: string | null },
): string | null {
  const ws = useWorkspaceStore.getState();
  ws.setContextPanelOpen(true);
  if (opts?.freshChat) {
    ws.setPaneConversationId(null);
    ws.clearPaneAgentExplicitSelection();
  }
  return bindFeaturePaneAgent(surface, {
    force: Boolean(opts?.resourceId) || Boolean(opts?.freshChat),
    appAgentRef: opts?.appAgentRef,
  });
}

export type PaneSendRefusal =
  | 'no-workspace'
  | 'conversation-outside-workspace'
  | 'agent-outside-workspace';

/** Why a pane send must not go out, or null when it may.
 *
 * The pane sends in the current workspace only: its agent must be on the
 * roster held for that workspace, and its conversation, when held here, must
 * belong to it. An empty agent goes: the API then picks among the agents the
 * caller may use in the workspace the request names. A conversation not held
 * here goes too: the send opens a new one in the current workspace.
 */
export function paneSendRefusal(
  agentId: string | null | undefined,
  conversationId: string | null | undefined,
): PaneSendRefusal | null {
  const ws = useWorkspaceStore.getState();
  const workspaceId = ws.currentWorkspaceId;
  if (!workspaceId) return 'no-workspace';
  if (conversationId) {
    const conversation = ws.conversations.find((c) => c.id === conversationId);
    if (conversation && conversation.workspaceId !== workspaceId) {
      return 'conversation-outside-workspace';
    }
  }
  if (agentId && !currentWorkspaceAgents().some((a) => a.id === agentId)) {
    return 'agent-outside-workspace';
  }
  return null;
}

/** Put the pane back on the current workspace after a refused send.
 *
 * Drops the threads of other workspaces and the agent choice, then binds the
 * section's agent from the current roster (the workspace default, or Abi).
 * While the roster held is another workspace's, the agent stays empty and the
 * roster is loaded: its arrival binds the pane.
 */
export function rebindPaneToCurrentWorkspace(
  surface: FeatureKey | null,
  opts?: { appAgentRef?: string | null },
): string | null {
  const workspaceId = useWorkspaceStore.getState().currentWorkspaceId;
  useWorkspaceStore.setState((state) => {
    const here = new Set(
      state.conversations.filter((c) => c.workspaceId === workspaceId).map((c) => c.id),
    );
    return {
      paneOpenTabIds: state.paneOpenTabIds.filter((id) => here.has(id)),
      paneConversationId:
        state.paneConversationId && here.has(state.paneConversationId)
          ? state.paneConversationId
          : null,
      paneAgent: '',
      paneAgentExplicitlySelected: false,
    };
  });
  if (workspaceId && useAgentsStore.getState().agentsWorkspaceId !== workspaceId) {
    void useAgentsStore.getState().fetchAgents(workspaceId);
  }
  return bindFeaturePaneAgent(surface, { force: true, appAgentRef: opts?.appAgentRef });
}
