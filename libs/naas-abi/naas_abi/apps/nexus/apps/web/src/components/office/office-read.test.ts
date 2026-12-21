// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { currentToasts } from '@/components/ui/toast';
import { OfficeReadFooter, OfficeReadPage, officeReadHint } from './office-read';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

describe('an item read on a phone', () => {
  it('ends by saying where to edit it, with one action', async () => {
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

  it('shows the loader while the item opens, then the item under an error if any', async () => {
    const props = { title: 'Q3', loader: createElement('p', null, 'Opening'), error: null, children: createElement('p', null, 'Body') };
    mounted = await mount(OfficeReadPage, { ...props, loading: true });
    expect(mounted.host.textContent).toBe('Opening');
    await mounted.unmount();
    mounted = await mount(OfficeReadPage, { ...props, loading: false, error: 'Could not load' });
    expect(mounted.host.querySelector('[role="alert"]')?.textContent).toBe('Could not load');
    expect(mounted.host.textContent).toBe('Could not loadBody');
  });
});
