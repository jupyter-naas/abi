// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { mount } from '@/lib/testing/mount';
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
  it("shows an open deck's repository and branch, and no Code workspace (#2207)", async () => {
    useSlidesStore.setState({ deckRepo: { repoId: 'abi/team', branch: 'slides/pitch' }, selectedSlug: 'pitch' });
    const text = await footer('/workspace/ws-1/slides/pitch');
    expect(text).toContain('abi/team');
    expect(text).toContain('slides/pitch');
    expect(text).not.toContain('Code workspace');
    expect(text).not.toContain('abi/monorepo');
  });

  it('shows no Code workspace on documents and workbooks (#2351)', async () => {
    expect(await footer('/workspace/ws-1/documents/notes')).not.toContain('Code workspace');
    expect(await footer('/workspace/ws-1/sheets/budget')).not.toContain('Code workspace');
  });

  it('keeps the Code workspace segment on the other surfaces', async () => {
    expect(await footer('/workspace/ws-1/chat')).toContain('Code workspace');
    expect(await footer('/workspace/ws-1/code/r/abi/team')).toContain('Code workspace');
  });
});
