import type { CodeRepo } from './code-repos';

/** A repository for a test, private and on `main` unless `extra` says otherwise. */
export const codeRepo = (repo_id: string, extra: Partial<CodeRepo> = {}): CodeRepo => ({
  repo_id,
  name: repo_id.split('/')[1],
  default_branch: 'main',
  clone_url: '',
  description: '',
  private: true,
  empty: false,
  updated_at: null,
  ...extra,
});
