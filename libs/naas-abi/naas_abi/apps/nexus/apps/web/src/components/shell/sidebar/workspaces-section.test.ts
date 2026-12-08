// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));

import { useWorkspaceStore, type Workspace } from '@/stores/workspace';
import { WorkspacesSection } from './workspaces-section';

const workspace = (id: string, name: string, organizationId: string, organizationName: string, group?: string) =>
  ({ id, name, slug: id, organizationId, organizationName, group, branches: [] }) as unknown as Workspace;

let mounted: Mounted | null = null;

beforeEach(() => {
  useWorkspaceStore.setState({
    workspaces: [
      workspace('ws-1', 'Alpha', 'org-1', 'Acme'),
      workspace('ws-2', 'Bravo', 'org-2', 'Beta', 'Audit'),
      workspace('ws-3', 'Charlie', 'org-2', 'Beta', 'Audit'),
    ],
    currentWorkspaceId: 'ws-1',
  });
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('Workspaces panel', () => {
  it("lists each organization's workspaces nested under its heading, the parent", async () => {
    mounted = await mount(WorkspacesSection, {});
    const organizations = [...mounted.host.querySelectorAll('section[data-organization]')];
    expect(organizations.map((s) => s.querySelector('h2 .truncate')?.textContent)).toEqual(['Acme', 'Beta']);

    const beta = organizations[1];
    const nested = beta.querySelector('[role="group"][aria-label="Workspaces of Beta"]');
    expect(nested).not.toBeNull();
    // The heading reads at least as large as the rows it holds.
    expect(beta.querySelector('h2')?.className).toContain('text-sm');
    expect([...nested!.querySelectorAll('button .truncate')].map((b) => b.textContent)).toEqual(['Bravo', 'Charlie']);
    expect(nested!.querySelector('h3')?.textContent).toBe('Audit2');
  });

  const names = (m: Mounted) => [...m.host.querySelectorAll('button .truncate')].map((b) => b.textContent);
  const subheadings = (m: Mounted) => [...m.host.querySelectorAll('h3')].map((h) => h.textContent);

  it('lists the workspaces of one organization with no group without an "Others" subheading', async () => {
    useWorkspaceStore.setState({
      workspaces: [workspace('ws-1', 'Alpha', 'org-1', 'Acme'), workspace('ws-2', 'Bravo', 'org-1', 'Acme')],
      currentWorkspaceId: 'ws-1',
    });
    mounted = await mount(WorkspacesSection, {});
    expect(mounted.host.querySelector('section[data-organization]')).toBeNull();
    expect(subheadings(mounted)).toEqual([]);
    expect(names(mounted)).toEqual(['Alpha', 'Bravo']);
  });

  it('keeps "Others" in one organization when named groups sit beside it', async () => {
    useWorkspaceStore.setState({
      workspaces: [workspace('ws-1', 'Alpha', 'org-1', 'Acme', 'Audit'), workspace('ws-2', 'Bravo', 'org-1', 'Acme')],
      currentWorkspaceId: 'ws-1',
    });
    mounted = await mount(WorkspacesSection, {});
    expect(subheadings(mounted)).toEqual(['Audit1', 'Others1']);
  });
});
