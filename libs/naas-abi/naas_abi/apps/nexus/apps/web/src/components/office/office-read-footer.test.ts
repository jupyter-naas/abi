// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { currentToasts } from '@/components/ui/toast';
import { OfficeReadFooter, officeReadHint } from './office-read-footer';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

describe('the end of an item read on a phone', () => {
  it('says where to edit it, with one action', async () => {
    mounted = await mount(OfficeReadFooter, { noun: 'deck' });
    expect(officeReadHint('deck')).toBe('Open Nexus on a larger screen to edit this deck');
    expect(mounted.host.textContent).toBe(`${officeReadHint('deck')}Copy link`);
    expect(mounted.host.querySelectorAll('button')).toHaveLength(1);
  });

  it("copies the page's link, to open it on a computer", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    mounted = await mount(OfficeReadFooter, { noun: 'document' });
    await mounted.click(mounted.host.querySelector('button'));
    await mounted.flush();
    expect(writeText).toHaveBeenCalledWith(window.location.href);
    expect(currentToasts().at(-1)?.title).toBe('Link copied');
  });
});
