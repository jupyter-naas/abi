/**
 * The stop of all agents (`/api/agent-sessions/agents-stop`, a platform administrator's) and
 * the live agents of a workspace (`/api/agent-sessions/live`, a workspace administrator's: the
 * list of anyone else is empty). Neither says what a session is about: no title, no message.
 */
import { AGENT_SESSIONS_API, errorFromBody } from './api';
import type { SessionState } from './types';

export interface AgentsStop {
  stopped: boolean;
  by: string | null;
  by_name: string | null;
  at: string | null;
  reason: string;
  /** How many live agents this stop ended. */
  ended: number;
}

export interface LiveAgent {
  id: string;
  owner: string;
  owner_name: string | null;
  workspace_id: string;
  profile_id: string;
  state: SessionState;
  created_at: string;
  last_activity_at: string;
  task_id: string | null;
}

type FetchFn = (url: string, init?: RequestInit) => Promise<Response>;

const id = encodeURIComponent;

export function createAgentsStopApi(fetchFn: FetchFn) {
  async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
    const res = await fetchFn(`${AGENT_SESSIONS_API}${path}`, init);
    if (!res.ok) throw errorFromBody(res.status, await res.json().catch(() => null));
    return (await res.json()) as T;
  }
  return {
    read: (signal?: AbortSignal) => call<AgentsStop>('/agents-stop', { signal }),
    change: (stopped: boolean, reason: string) =>
      call<AgentsStop>('/agents-stop', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ stopped, reason }),
      }),
    live: (workspaceId: string, signal?: AbortSignal) =>
      call<{ items: LiveAgent[] }>(`/live?workspace_id=${id(workspaceId)}`, { signal }),
    end: (workspaceId: string, sessionId: string) =>
      call<LiveAgent>(`/live/${id(sessionId)}/stop?workspace_id=${id(workspaceId)}`, { method: 'POST' }),
  };
}

export type AgentsStopApi = ReturnType<typeof createAgentsStopApi>;

/** The name of who runs an agent, else their id. */
export const ownerOf = (agent: LiveAgent): string => agent.owner_name || agent.owner;
