/**
 * The addresses of a repository's pages in Code, and of its agent sessions:
 *
 *   /workspace/{id}/code/r/{owner}/{repo}                     → its files (`?ref=` a branch)
 *   /workspace/{id}/code/r/{owner}/{repo}/sessions            → its agent sessions
 *   /workspace/{id}/code/r/{owner}/{repo}/sessions/new        → the start form (`?branch=`, `?prompt=`)
 *   /workspace/{id}/code/r/{owner}/{repo}/sessions/{session}  → one session
 *   /workspace/{id}/code/r/{owner}/{repo}/pulls?new=1         → a new pull request (`&source=`, `&target=`, `&title=`)
 *
 * The Code agent of the chat gives the start form's address too (`session_form_path` in
 * `naas_abi/tools/code_tools.py`): change both together.
 */

export const NEW_SESSION_SLUG = 'new';

function withQuery(path: string, params: Record<string, string | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) if (value) search.set(key, value);
  const text = search.toString();
  return text ? `${path}?${text}` : path;
}

/** `repoId` is `owner/name`: the path keeps its slash. */
export function codeRepoPath(workspaceId: string, repoId: string, branch?: string | null): string {
  return withQuery(`/workspace/${workspaceId}/code/r/${repoId}`, { ref: branch });
}

export function repoSessionsPath(workspaceId: string, repoId: string): string {
  return `${codeRepoPath(workspaceId, repoId)}/sessions`;
}

export function repoSessionPath(workspaceId: string, repoId: string, sessionId: string): string {
  return `${repoSessionsPath(workspaceId, repoId)}/${encodeURIComponent(sessionId)}`;
}

export function newRepoSessionPath(workspaceId: string, repoId: string, branch?: string | null): string {
  return withQuery(`${repoSessionsPath(workspaceId, repoId)}/${NEW_SESSION_SLUG}`, { branch });
}

export function repoPullPath(workspaceId: string, repoId: string, number: number): string {
  return `${codeRepoPath(workspaceId, repoId)}/pulls/${number}`;
}

export function newPullPath(
  workspaceId: string,
  repoId: string,
  fields: { source: string; target?: string | null; title?: string | null },
): string {
  return withQuery(`${codeRepoPath(workspaceId, repoId)}/pulls`, { new: '1', ...fields });
}

const SESSION_PAGE = /^(\/workspace\/[^/]+\/code\/r\/[^/]+\/[^/]+\/sessions)\/[^/]+\/?$/;

/** The sessions tab a session (or the start form) at `pathname` goes back to; null elsewhere. */
export function repoSessionsBack(pathname: string | null | undefined): string | null {
  return (pathname && SESSION_PAGE.exec(pathname)?.[1]) || null;
}
