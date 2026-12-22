// @vitest-environment jsdom
import { createElement, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { MEDIA } from '@/lib/breakpoints';
import { ViewBarSearch } from './view-bar-search';

let phone = false;

function SearchBox() {
  const [value, setValue] = useState('');
  return createElement(ViewBarSearch, { value, onChange: setValue });
}

let mounted: Mounted | null = null;
beforeEach(() => {
  phone = false;
  vi.stubGlobal('matchMedia', (query: string) => ({
    get matches() {
      return phone && query === MEDIA.mobile;
    },
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

describe('ViewBarSearch', () => {
  it('shows the field on a wide screen', async () => {
    mounted = await mount(SearchBox, {});
    expect(mounted.host.querySelector('input[placeholder="Search"]')).not.toBeNull();
    expect(mounted.host.querySelector('button[aria-label="Search"]')).toBeNull();
  });
});

describe('ViewBarSearch on a phone', () => {
  beforeEach(() => {
    phone = true;
  });

  it('is an icon that opens the field on click', async () => {
    mounted = await mount(SearchBox, {});
    expect(mounted.host.querySelector('input[placeholder="Search"]')).toBeNull();
    const icon = mounted.host.querySelector('button[aria-label="Search"]');
    expect(icon).not.toBeNull();
    await mounted.click(icon);
    const field = mounted.host.querySelector<HTMLInputElement>('input[placeholder="Search"]');
    expect(field).not.toBeNull();
    expect(document.activeElement).toBe(field);
    await mounted.type(field, 'invoice');
    expect(field?.value).toBe('invoice');
  });

  it('keeps a filled query visible', async () => {
    function Filled() {
      const [value, setValue] = useState('invoice');
      return createElement(ViewBarSearch, { value, onChange: setValue });
    }
    mounted = await mount(Filled, {});
    expect(mounted.host.querySelector<HTMLInputElement>('input[placeholder="Search"]')?.value).toBe('invoice');
    expect(mounted.host.querySelector('button[aria-label="Search"]')).toBeNull();
  });

  it('says when the field is shown instead of the icon', async () => {
    const seen: boolean[] = [];
    function Reported() {
      const [value, setValue] = useState('');
      return createElement(ViewBarSearch, { value, onChange: setValue, onExpandedChange: (open: boolean) => seen.push(open) });
    }
    mounted = await mount(Reported, {});
    await mounted.click(mounted.host.querySelector('button[aria-label="Search"]'));
    mounted.host.querySelector<HTMLInputElement>('input[placeholder="Search"]')!.blur();
    await mounted.flush();
    expect(seen).toEqual([false, true, false]);
  });

  it('returns to the icon when an empty field is left', async () => {
    mounted = await mount(SearchBox, {});
    await mounted.click(mounted.host.querySelector('button[aria-label="Search"]'));
    const field = mounted.host.querySelector<HTMLInputElement>('input[placeholder="Search"]')!;
    field.blur();
    await mounted.flush();
    expect(mounted.host.querySelector('input[placeholder="Search"]')).toBeNull();
    expect(mounted.host.querySelector('button[aria-label="Search"]')).not.toBeNull();
  });
});
