// @vitest-environment jsdom
/**
 * Workspace settings › Orchestrations while it reads (#2064): no count before the offer says which
 * modules are listed, and a failed read says so, with Try again, instead of "No orchestrations".
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const ITEMS = vi.hoisted(() =>
  Array.from({ length: 45 }, (_, i) => ({
    type: 'workflow',
    module_id: i < 30 ? 'acme.people' : 'acme.other',
    name: `flow-${i + 1}`,
    display_name: `Flow ${i + 1}`,
    description: '',
  })),
);
// What the page's reads do: the orchestrations' answer, and the offer held until `offer` resolves.
const READS = vi.hoisted(() => ({
  fetch: async (_workspaceId: string) => ITEMS as unknown[],
  offer: null as Promise<void> | null,
}));

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(''),
  useParams: () => ({ workspaceId: 'ws-1' }),
  usePathname: () => '/workspace/ws-1/settings/orchestrations',
  useRouter: () => ({ push: () => undefined }),
}));
vi.mock('./workflows-model', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./workflows-model')>()),
  fetchWorkflowSettings: (workspaceId: string) => READS.fetch(workspaceId),
}));
vi.mock('@/lib/access-model/workspace-offer', async (importOriginal) => {
  const { moduleItemsFake } = await import('@/lib/testing/module-items-fake');
  const offer = {
    read: async (...args: Parameters<typeof moduleItemsFake.offer.read>) => {
      if (READS.offer) await READS.offer;
      return moduleItemsFake.offer.read(...args);
    },
    save: (...args: Parameters<typeof moduleItemsFake.offer.save>) => moduleItemsFake.offer.save(...args),
  };
  return { ...(await importOriginal<object>()), createOfferApi: () => offer };
});
vi.mock('@/lib/iam-admin/api', async (importOriginal) => {
  const { moduleItemsFake } = await import('@/lib/testing/module-items-fake');
  return { ...(await importOriginal<object>()), createIamAdminApi: () => moduleItemsFake.iam };
});
vi.mock('@/hooks/use-workspace-resources', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  reloadWorkspaceResources: async () => undefined,
}));

import WorkflowsSettingsPage from './workflows';
import { moduleItemsFake } from '@/lib/testing/module-items-fake';

let mounted: Mounted | null = null;
beforeEach(() => {
  READS.fetch = async () => ITEMS;
  READS.offer = null;
  // The workspace offers acme.people alone: 30 of the 45 are listed.
  moduleItemsFake.set({ offered: { agents: [{ module: 'acme.people', name: '*' }] } });
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

const badge = (m: Mounted) => m.host.querySelector('h2')?.nextElementSibling?.textContent ?? null;

describe('Workspace settings › Orchestrations while it reads (#2064)', () => {
  it('shows no count until the offer is read, then the final one', async () => {
    let answer!: () => void;
    READS.offer = new Promise<void>((resolve) => (answer = resolve));
    const m = (mounted = await mount(WorkflowsSettingsPage, {}));
    await m.flush();
    // The 45 are read, the modules offered are not known: no "45 orchestrations".
    expect(m.host.textContent).toContain('Loading orchestrations…');
    expect(badge(m)).toBeNull();

    answer();
    await m.flush();
    await m.flush();
    expect(badge(m)).toBe('30 orchestrations');
  });

  it('says a failed read failed, with Try again, instead of "No orchestrations"', async () => {
    let reads = 0;
    READS.fetch = async () => {
      reads += 1;
      if (reads === 1) throw new Error('The API did not answer.');
      return ITEMS;
    };
    const m = (mounted = await mount(WorkflowsSettingsPage, {}));
    await m.flush();
    expect(m.host.querySelector('[role="alert"]')?.textContent).toContain('The API did not answer.');
    expect(m.host.textContent).not.toContain('No orchestrations in this workspace');
    expect(badge(m)).toBeNull();

    await m.click(m.host.querySelector('[data-action="retry"]'));
    await m.flush();
    expect(reads).toBe(2);
    expect(m.host.querySelector('[role="alert"]')).toBeNull();
    expect(badge(m)).toBe('30 orchestrations');
  });
});
