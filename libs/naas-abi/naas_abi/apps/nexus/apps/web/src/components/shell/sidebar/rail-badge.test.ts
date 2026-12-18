// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { RailBadgeMark, orchestrationsBadge, railLabel } from './rail-badge';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('rail badges', () => {
  it('says the failed runs not seen, or nothing', () => {
    expect(orchestrationsBadge(null)).toBeNull();
    expect(orchestrationsBadge('1')).toEqual({ text: '1', title: '1 failed run since you last looked' });
    expect(orchestrationsBadge('50+')?.title).toBe('50+ failed runs since you last looked');
  });

  it('names the item with its badge for screen readers', () => {
    expect(railLabel('Orchestrations', null)).toBe('Orchestrations');
    expect(railLabel('Orchestrations', { text: '3', title: '3 failed runs since you last looked' })).toBe(
      'Orchestrations, 3 failed runs since you last looked',
    );
  });

  it('draws the count on the icon, or at the end of a labelled row', async () => {
    const badge = { text: '3', title: '3 failed runs since you last looked' };
    mounted = await mount(RailBadgeMark, { badge, labeled: false });
    const mark = mounted.host.querySelector('[data-rail-badge]');
    expect(mark?.textContent).toBe('3');
    expect(mark?.className).toContain('absolute');
    await mounted.unmount();

    mounted = await mount(RailBadgeMark, { badge, labeled: true });
    expect(mounted.host.querySelector('[data-rail-badge]')?.className).toContain('ml-auto');
    await mounted.unmount();

    mounted = await mount(RailBadgeMark, { badge: null, labeled: true });
    expect(mounted.host.querySelector('[data-rail-badge]')).toBeNull();
  });
});
