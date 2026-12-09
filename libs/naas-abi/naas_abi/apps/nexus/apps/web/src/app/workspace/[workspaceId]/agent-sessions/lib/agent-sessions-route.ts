/**
 * The agent sessions URL drives the mobile list-then-detail shell.
 *
 *   /workspace/{id}/agent-sessions            → the list (mobile) / "pick or start" (desktop)
 *   /workspace/{id}/agent-sessions/new        → the start form
 *   /workspace/{id}/agent-sessions/{session}  → the session page
 *
 * The session page's path is fixed: the "Needs you" items of a wait link to it.
 */

export const NEW_SESSION_SLUG = 'new';

export interface AgentSessionsRoute {
  isAgentSessionsRoute: boolean;
  /** The session open, or null for the list and the start form. */
  sessionId: string | null;
  isNew: boolean;
  /** A detail screen: the start form or a session. */
  isDetail: boolean;
}

// Lookahead, not a consumed terminator: see chat-route.ts.
const SEGMENT = /\/workspace\/[^/?#]+\/agent-sessions(?:\/([^/?#]+))?(?=[/?#]|$)/;

/** A path segment, decoded; a malformed escape (`%E0%A4`) gives the segment as it is. */
export function decodeSegment(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

export function parseAgentSessionsRoute(pathname: string | null | undefined): AgentSessionsRoute {
  const match = pathname ? SEGMENT.exec(pathname) : null;
  if (!match) return { isAgentSessionsRoute: false, sessionId: null, isNew: false, isDetail: false };
  const slug = match[1] ? decodeSegment(match[1]) : null;
  const isNew = slug === NEW_SESSION_SLUG;
  return {
    isAgentSessionsRoute: true,
    sessionId: slug && !isNew ? slug : null,
    isNew,
    isDetail: slug !== null,
  };
}

export function agentSessionsPath(workspaceId: string): string {
  return `/workspace/${workspaceId}/agent-sessions`;
}

export function newAgentSessionPath(workspaceId: string): string {
  return `${agentSessionsPath(workspaceId)}/${NEW_SESSION_SLUG}`;
}

export function agentSessionPath(workspaceId: string, sessionId: string): string {
  return `${agentSessionsPath(workspaceId)}/${encodeURIComponent(sessionId)}`;
}
