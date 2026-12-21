// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { msg, type Message } from '@/i18n/message';
import { renderWithIntl, testTranslator } from '@/i18n/testing';
import { mount, type Mounted } from '@/lib/testing/mount';
import { RailBadgeMark, orchestrationsBadge, useRailLabel, type RailBadge } from './rail-badge';

const t = testTranslator();
const english = (m: Message | undefined) => (m ? t(m.key as never, m.values as never) : undefined);
const threeFailed = msg('shell.sidebar.rail.failedRuns', { count: 3 });

function RailLabel({ label, badge }: { label: string; badge: RailBadge | null }) {
  return createElement('span', null, useRailLabel()(label, badge));
}

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('rail badges', () => {
  it('says the failed runs not seen, or nothing', () => {
    expect(orchestrationsBadge(null)).toBeNull();
    expect(orchestrationsBadge('1')?.text).toBe('1');
    expect(english(orchestrationsBadge('1')?.title)).toBe('1 failed run since you last looked');
    expect(english(orchestrationsBadge('50+')?.title)).toBe('50+ failed runs since you last looked');
  });

  it('names the item with its badge for screen readers', () => {
    expect(renderWithIntl(createElement(RailLabel, { label: 'Orchestrations', badge: null }))).toBe('<span>Orchestrations</span>');
    expect(renderWithIntl(createElement(RailLabel, { label: 'Orchestrations', badge: { text: '3', title: threeFailed } }))).toBe(
      '<span>Orchestrations, 3 failed runs since you last looked</span>',
    );
  });

  it('draws the count on the icon, or at the end of a labelled row', async () => {
    const badge = { text: '3', title: threeFailed };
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
