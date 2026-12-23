import { describe, expect, it } from 'vitest';
import { NOT_LINKED, githubLinkPath, linkRequest, linkSavable, publishShown, type GitHubLink } from './github-link';

const LINKED: GitHubLink = {
  linked: true,
  repo: 'acme/project',
  folder: 'src/team',
  token_set: true,
  code_repo_id: 'abi/team',
};

describe('the GitHub link', () => {
  it('shows Publish on the workspace Code repository only, once linked', () => {
    expect(publishShown(LINKED, 'abi/team')).toBe(true);
    expect(publishShown(LINKED, 'abi/other')).toBe(false);
    expect(publishShown(NOT_LINKED, 'abi/team')).toBe(false);
    expect(publishShown({ ...LINKED, linked: false }, 'abi/team')).toBe(false);
    expect(publishShown({ ...LINKED, code_repo_id: null }, 'abi/team')).toBe(false);
    expect(publishShown(null, 'abi/team')).toBe(false);
  });

  it('keeps the saved token when the field is left empty', () => {
    expect(linkRequest({ repo: ' acme/project ', folder: 'src/team', token: '  ' })).toEqual({
      repo: 'acme/project',
      folder: 'src/team',
    });
    expect(linkRequest({ repo: 'acme/project', folder: 'src/team', token: 'ghp_x' })).toEqual({
      repo: 'acme/project',
      folder: 'src/team',
      token: 'ghp_x',
    });
  });

  it('saves once there is a repository, a folder and a token, new or saved', () => {
    const draft = { repo: 'acme/project', folder: 'src/team', token: '' };
    expect(linkSavable(draft, NOT_LINKED)).toBe(false);
    expect(linkSavable({ ...draft, token: 'ghp_x' }, NOT_LINKED)).toBe(true);
    expect(linkSavable(draft, LINKED)).toBe(true);
    expect(linkSavable({ ...draft, folder: ' ' }, LINKED)).toBe(false);
  });

  it('names the workspace in the query', () => {
    expect(githubLinkPath('ws 1')).toBe('/api/github-link?workspace_id=ws%201');
    expect(githubLinkPath('ws-1', '/publish')).toBe('/api/github-link/publish?workspace_id=ws-1');
  });
});
