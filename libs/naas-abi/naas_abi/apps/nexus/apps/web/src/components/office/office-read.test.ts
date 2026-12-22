// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { currentToasts } from '@/components/ui/toast';
import { msg } from '@/i18n/message';
import { testTranslator } from '@/i18n/testing';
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
    const t = testTranslator();
    expect(officeReadHint('this deck')).toEqual(msg('shell.desktopOnly.edit', { target: 'this deck' }));
    expect(mounted.host.textContent).toBe(`${t('shell.desktopOnly.edit', { target: 'this deck' })}Copy link`);
    expect(mounted.host.querySelectorAll('button')).toHaveLength(1);
  });

  it('says it in French', async () => {
    mounted = await mount(OfficeReadFooter, { noun: 'deck' }, { locale: 'fr' });
    expect(mounted.host.textContent).toBe(
      `${testTranslator('fr')('shell.desktopOnly.edit', { target: 'cette présentation' })}Copier le lien`,
    );
  });

  it("copies the page's link, to open it on a computer", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    mounted = await mount(OfficeReadFooter, { noun: 'document' });
    await mounted.click(mounted.host.querySelector('button'));
    await mounted.flush();
    expect(writeText).toHaveBeenCalledWith(window.location.href);
    expect(currentToasts().at(-1)?.title).toEqual(msg('shell.desktopOnly.linkCopied'));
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
