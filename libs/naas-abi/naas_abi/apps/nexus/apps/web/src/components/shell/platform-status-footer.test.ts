// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { mount } from '@/lib/testing/mount';
import { useCodeStore } from '@/stores/code';
import { useSlidesStore } from '@/stores/slides';

const nav = vi.hoisted(() => ({ pathname: '/' }));

vi.mock('next/navigation', () => ({
  usePathname: () => nav.pathname,
  useRouter: () => ({ push: () => {}, refresh: () => {} }),
}));

const { PlatformStatusFooter } = await import('./platform-status-footer');

async function footer(pathname: string): Promise<string> {
  nav.pathname = pathname;
  const mounted = await mount(PlatformStatusFooter, {});
  const text = mounted.host.textContent || '';
  await mounted.unmount();
  return text;
}

describe('PlatformStatusFooter', () => {
  it("shows an open deck's repository and branch (#2207)", async () => {
    useSlidesStore.setState({ deckRepo: { repoId: 'abi/team', branch: 'slides/pitch' }, selectedSlug: 'pitch' });
    const text = await footer('/workspace/ws-1/slides/pitch');
    expect(text).toContain('abi/team');
    expect(text).toContain('slides/pitch');
    expect(text).not.toContain('abi/monorepo');
  });

  it('names the open repository and its branch, and no runtime, in Code', async () => {
    useCodeStore.setState({ selectedRepoId: 'abi/team', activeBranch: 'feat/x' });
    const text = await footer('/workspace/ws-1/code/r/abi/team');
    expect(text).toContain('abi/team');
    expect(text).toContain('feat/x');
    expect(text).not.toContain('workspace');
  });
});
