import { describe, expect, it } from 'vitest';
import { selectedRepoTarget } from './selected-repo-redirect';

const base = { workspaceId: 'ws-1', tab: 'branches', query: '' };

describe('selectedRepoTarget', () => {
  it("opens the tab of the selected repository, query kept", () => {
    expect(selectedRepoTarget({ ...base, repoId: 'acme/app', defaultRepoChecked: false, query: 'new=1' })).toBe(
      '/workspace/ws-1/code/r/acme/app/branches?new=1',
    );
  });

  it('waits while the default repository is being asked for', () => {
    expect(selectedRepoTarget({ ...base, repoId: '', defaultRepoChecked: false })).toBeNull();
  });

  it('opens the Code home when there is no repository to open', () => {
    expect(selectedRepoTarget({ ...base, repoId: '', defaultRepoChecked: true })).toBe('/workspace/ws-1/code');
  });

  it('does nothing without a workspace', () => {
    expect(selectedRepoTarget({ ...base, workspaceId: '', repoId: 'acme/app', defaultRepoChecked: true })).toBeNull();
  });
});
