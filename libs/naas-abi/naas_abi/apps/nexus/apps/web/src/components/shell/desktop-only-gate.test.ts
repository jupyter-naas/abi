// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Code } from 'lucide-react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { currentToasts } from '@/components/ui/toast';
import { DesktopOnlyGate, desktopOnlyMessage } from './desktop-only-gate';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

describe('the desktop-only gate (#2100)', () => {
  it("says, under the feature's icon, to open Nexus on a larger screen, with one action", async () => {
    mounted = await mount(DesktopOnlyGate, { feature: { label: 'Code', icon: Code } });
    expect(mounted.host.textContent).toBe(`${desktopOnlyMessage('Code')}Copy link`);
    expect(desktopOnlyMessage('Code')).toBe('Open Nexus on a larger screen to use Code');
    expect(mounted.host.querySelector('svg')).not.toBeNull();
    expect(mounted.host.querySelectorAll('button')).toHaveLength(1);
  });

  it("copies the page's link, to open it on a computer", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    mounted = await mount(DesktopOnlyGate, { feature: { label: 'Code', icon: Code } });
    await mounted.click(mounted.host.querySelector('button'));
    await mounted.flush();
    expect(writeText).toHaveBeenCalledWith(window.location.href);
    expect(currentToasts().at(-1)?.title).toBe('Link copied');
  });

  it('says so when the browser has no clipboard (plain http, some webviews)', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    mounted = await mount(DesktopOnlyGate, { feature: { label: 'Code', icon: Code } });
    await mounted.click(mounted.host.querySelector('button'));
    expect(currentToasts().at(-1)?.title).toBe('The link could not be copied');
  });
});
