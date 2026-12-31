/** What a chat message says of the repository that is open in Code. */
export interface CodeChatContext {
  coding: {
    repo_id: string;
    /** Left out while the page does not know it: the agent's tools take the default branch. */
    branch?: string;
    path: string;
  };
}

/** `branch` is the one open for `selectedRepo`: it says nothing of another repository. */
export function codeChatContext(pathname: string | null, selectedRepo: string, branch: string | null): CodeChatContext | null {
  if (!pathname?.includes('/code/r/')) return null;
  const match = pathname.match(/\/code\/r\/([^/]+)\/([^/]+)/);
  const repoId = match ? `${match[1]}/${match[2]}` : selectedRepo;
  if (!repoId) return null;
  return { coding: { repo_id: repoId, ...(branch && repoId === selectedRepo ? { branch } : {}), path: '.' } };
}
