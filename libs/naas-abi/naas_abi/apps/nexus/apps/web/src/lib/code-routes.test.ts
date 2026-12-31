import { describe, expect, it } from 'vitest';
import { codeRepoPath, newPullPath, newRepoSessionPath, repoSessionPath, repoSessionsBack, repoSessionsPath } from './code-routes';

describe('the addresses of a repository in Code', () => {
  it('carries the branch, escaped', () => {
    expect(codeRepoPath('w1', 'acme/app')).toBe('/workspace/w1/code/r/acme/app');
    expect(codeRepoPath('w1', 'acme/app', 'feat/x#1')).toBe('/workspace/w1/code/r/acme/app?ref=feat%2Fx%231');
    expect(newRepoSessionPath('w1', 'acme/app', 'feat/x')).toBe('/workspace/w1/code/r/acme/app/sessions/new?branch=feat%2Fx');
    expect(newRepoSessionPath('w1', 'acme/app', '')).toBe('/workspace/w1/code/r/acme/app/sessions/new');
  });

  it('fills in a new pull request', () => {
    const url = new URL(newPullPath('w1', 'acme/app', { source: 'agent/a', target: 'main', title: 'Fix & test' }), 'http://x');
    expect(url.pathname).toBe('/workspace/w1/code/r/acme/app/pulls');
    expect(Object.fromEntries(url.searchParams)).toEqual({ new: '1', source: 'agent/a', target: 'main', title: 'Fix & test' });
  });

  it('knows the pages that go back to the sessions tab', () => {
    const tab = repoSessionsPath('w1', 'acme/app');
    expect(repoSessionsBack(repoSessionPath('w1', 'acme/app', 's/1'))).toBe(tab);
    expect(repoSessionsBack(newRepoSessionPath('w1', 'acme/app'))).toBe(tab);
    for (const path of [tab, codeRepoPath('w1', 'acme/app'), '/workspace/w1/agent-sessions/s1', null, undefined])
      expect(repoSessionsBack(path)).toBeNull();
  });
});
