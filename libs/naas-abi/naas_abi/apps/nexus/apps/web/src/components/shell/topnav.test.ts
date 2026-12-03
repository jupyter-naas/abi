// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('next/link', () => ({
  default: ({ href, children, ...rest }: { href: string; children: unknown }) =>
    createElement('a', { href, ...rest }, children as never),
}));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => '/workspace/ws-1/slides/board-deck',
}));
vi.mock('@/hooks/use-is-mobile', () => ({ useIsMobile: () => false }));
vi.mock('./quick-open', () => ({ QuickOpen: () => null }));

import { useWorkspaceStore } from '@/stores/workspace';
import { TopNav } from './topnav';

let mounted: Mounted | null = null;

beforeEach(() => {
  useWorkspaceStore.setState({ currentWorkspaceId: 'ws-1', activityPanelOpen: false, contextPanelOpen: false });
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('TopNav', () => {
  it('toggles the Activity panel from its button, beside the Abi pane toggle', async () => {
    mounted = await mount(TopNav, {});
    const activity = mounted.host.querySelector('button[aria-label="Toggle activity panel"]');
    const abi = mounted.host.querySelector('button[aria-label="Toggle Abi chat pane"]');
    expect(activity?.nextElementSibling).toBe(abi);
    expect(activity?.getAttribute('aria-pressed')).toBe('false');

    await mounted.click(activity);
    expect(useWorkspaceStore.getState().activityPanelOpen).toBe(true);
    expect(activity?.getAttribute('aria-pressed')).toBe('true');
    // On reads as on: a background, not only a darker icon.
    expect(activity?.className).toContain('bg-muted');
    // The Abi pane stays as it was.
    expect(useWorkspaceStore.getState().contextPanelOpen).toBe(false);

    await mounted.click(activity);
    expect(useWorkspaceStore.getState().activityPanelOpen).toBe(false);
    expect(activity?.getAttribute('aria-pressed')).toBe('false');
    expect(activity?.className.split(' ')).not.toContain('bg-muted');
  });
});
