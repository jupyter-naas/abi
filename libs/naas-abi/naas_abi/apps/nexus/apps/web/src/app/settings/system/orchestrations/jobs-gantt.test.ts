// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { createElement } from 'react';
import * as Tooltip from '@radix-ui/react-tooltip';
import { mount, type Mounted } from '@/lib/testing/mount';
import { MEDIA } from '@/lib/breakpoints';
import { stubMatchMedia } from '@/lib/testing/match-media';
import { RunsFrameBar } from './jobs-gantt';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const props = {
  kind: 'all' as const,
  onKind: () => undefined,
  window: '24' as const,
  onWindow: () => undefined,
  offset: 0,
  onOffset: () => undefined,
};

// The bar's hints need the page's tooltip provider.
const FrameBar = () => createElement(Tooltip.Provider, null, createElement(RunsFrameBar, props));

const lists = () => [...document.querySelectorAll<HTMLElement>('[role="tablist"]')];

describe('RunsFrameBar', () => {
  it('fills its lines with the two switches on a phone', async () => {
    stubMatchMedia([MEDIA.phone, MEDIA.mobile]);
    mounted = await mount(FrameBar, {});
    expect(lists().map((list) => list.getAttribute('aria-label'))).toEqual(['Runs kind', 'Timeline window']);
    for (const list of lists()) expect(list.className).toContain('w-full');
  });
});
