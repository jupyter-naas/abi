import { authFetch } from '@/stores/auth';

/**
 * A workspace's GitHub link (#2210), as `GET /api/github-link?workspace_id=` shows it: the
 * repository and the folder its module is published to, whether a token is saved. The token
 * itself never comes back.
 */
export interface GitHubLink {
  linked: boolean;
  repo: string | null;
  folder: string | null;
  token_set: boolean;
  /** The workspace's Code repository (`owner/name`): the page that shows Publish. */
  code_repo_id: string | null;
}

/** What Publish answers: the review branch and its draft pull request. */
export interface GitHubPublication {
  branch: string;
  url: string | null;
  commit_sha: string | null;
  pull_request_url: string | null;
  target_path: string;
}

export const NOT_LINKED: GitHubLink = {
  linked: false,
  repo: null,
  folder: null,
  token_set: false,
  code_repo_id: null,
};

export function githubLinkPath(workspaceId: string, action = ''): string {
  return `/api/github-link${action}?workspace_id=${encodeURIComponent(workspaceId)}`;
}

/** The link; null when it cannot be read (the code section is not the caller's, or is off). */
export async function readGitHubLink(workspaceId: string): Promise<GitHubLink | null> {
  try {
    const res = await authFetch(githubLinkPath(workspaceId));
    if (!res.ok) return null;
    return { ...NOT_LINKED, ...((await res.json()) as Partial<GitHubLink>) };
  } catch {
    return null;
  }
}

/** Publish shows on the workspace's own Code repository, once it is linked; nowhere else. */
export function publishShown(link: GitHubLink | null, repoId: string): boolean {
  return Boolean(link?.linked && link.code_repo_id && link.code_repo_id === repoId);
}

/** The body of a save: an empty token keeps the saved one. */
export function linkRequest(draft: { repo: string; folder: string; token: string }) {
  const token = draft.token.trim();
  return { repo: draft.repo.trim(), folder: draft.folder.trim(), ...(token ? { token } : {}) };
}

/** Whether Save can run: a repository and a folder, and a token unless one is saved. */
export function linkSavable(
  draft: { repo: string; folder: string; token: string },
  link: GitHubLink | null
): boolean {
  const body = linkRequest(draft);
  if (!body.repo || !body.folder) return false;
  return Boolean(body.token || link?.token_set);
}

/** The API's own message of a refusal (shown as received), else null. */
export async function refusal(res: Response): Promise<string | null> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    return typeof body.detail === 'string' ? body.detail : null;
  } catch {
    return null;
  }
}
