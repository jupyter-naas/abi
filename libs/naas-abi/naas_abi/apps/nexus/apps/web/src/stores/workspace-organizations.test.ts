// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest';

import { useWorkspaceOrganizationsStore } from './workspace-organizations';

const STORAGE_KEY = 'nexus-workspace-organizations';

beforeEach(() => {
  localStorage.clear();
  useWorkspaceOrganizationsStore.setState({ collapsedOrganizations: [] });
});

describe('the folded organizations of the workspace list', () => {
  it('starts with every organization open', () => {
    expect(useWorkspaceOrganizationsStore.getInitialState().collapsedOrganizations).toEqual([]);
  });

  it('folds an organization, then opens it again', () => {
    const { toggleOrganization } = useWorkspaceOrganizationsStore.getState();
    toggleOrganization('org-a');
    toggleOrganization('personal');
    expect(useWorkspaceOrganizationsStore.getState().collapsedOrganizations).toEqual(['org-a', 'personal']);
    toggleOrganization('org-a');
    expect(useWorkspaceOrganizationsStore.getState().collapsedOrganizations).toEqual(['personal']);
  });

  it('keeps only the folded organizations across reloads', async () => {
    useWorkspaceOrganizationsStore.getState().toggleOrganization('org-a');
    const stored = localStorage.getItem(STORAGE_KEY) ?? '{}';
    expect(JSON.parse(stored).state).toEqual({ collapsedOrganizations: ['org-a'] });

    // A reload: the page starts from the defaults, then reads what the browser kept.
    useWorkspaceOrganizationsStore.setState({ collapsedOrganizations: [] });
    localStorage.setItem(STORAGE_KEY, stored);
    await useWorkspaceOrganizationsStore.persist.rehydrate();
    expect(useWorkspaceOrganizationsStore.getState().collapsedOrganizations).toEqual(['org-a']);
  });

  it('reads a stored value that is not a list of organizations as none folded', async () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ state: { collapsedOrganizations: 'org-a' }, version: 0 }));
    await useWorkspaceOrganizationsStore.persist.rehydrate();
    expect(useWorkspaceOrganizationsStore.getState().collapsedOrganizations).toEqual([]);
  });
});
