// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Code } from 'lucide-react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { currentToasts } from '@/components/ui/toast';
import { msg } from '@/i18n/message';
import { testTranslator } from '@/i18n/testing';
import { DesktopOnlyGate, desktopOnlyMessage } from './desktop-only-gate';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

describe('the desktop-only gate (#2100)', () => {
  it("says, under the feature's icon, to open Nexus on a larger screen, with one action", async () => {
    mounted = await mount(DesktopOnlyGate, { feature: { id: 'code', icon: Code } });
    expect(mounted.host.textContent).toBe('Open Nexus on a larger screen to use CodeCopy link');
    expect(desktopOnlyMessage('Code')).toEqual(msg('shell.desktopOnly.use', { target: 'Code' }));
    expect(testTranslator('fr')('shell.desktopOnly.use', { target: 'Code' })).toContain('Code');
    expect(mounted.host.querySelector('svg')).not.toBeNull();
    expect(mounted.host.querySelectorAll('button')).toHaveLength(1);
  });

  it("copies the page's link, to open it on a computer", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    mounted = await mount(DesktopOnlyGate, { feature: { id: 'code', icon: Code } });
    await mounted.click(mounted.host.querySelector('button'));
    await mounted.flush();
    expect(writeText).toHaveBeenCalledWith(window.location.href);
    expect(currentToasts().at(-1)?.title).toEqual(msg('shell.desktopOnly.linkCopied'));
  });

  it('says so when the browser has no clipboard (plain http, some webviews)', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    mounted = await mount(DesktopOnlyGate, { feature: { id: 'code', icon: Code } });
    await mounted.click(mounted.host.querySelector('button'));
    expect(currentToasts().at(-1)?.title).toEqual(msg('shell.desktopOnly.copyFailed'));
  });
});
