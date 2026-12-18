// @vitest-environment jsdom
/**
 * Every workspace feature route has a loading state (#2063): Next renders its `loading.tsx` at
 * once on navigation, so a rail click shows the new feature loading, never the previous page.
 */
import { existsSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

// Routes that are not a feature the rail opens: settings has its own loading state, and the
// not-available page renders at once.
const NOT_FEATURES = new Set(['settings', 'not-available']);
const features = readdirSync(__dirname).filter(
  (name) => statSync(join(__dirname, name)).isDirectory() && !NOT_FEATURES.has(name),
);

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('workspace feature routes (#2063)', () => {
  it('lists the features of the workspace', () => {
    expect(features).toEqual(expect.arrayContaining(['chat', 'search', 'slides', 'code', 'maps', 'home']));
  });

  it.each(features)('%s has a loading state that says the feature is loading', async (feature) => {
    expect(existsSync(join(__dirname, feature, 'loading.tsx')), `${feature}/loading.tsx`).toBe(true);
    const { default: RouteLoading } = await import(`./${feature}/loading.tsx`);
    mounted = await mount(RouteLoading, {});
    const state = mounted.host.querySelector('[data-feature-loading] [role="status"]');
    expect(state?.getAttribute('aria-busy')).toBe('true');
    expect(state?.textContent).toMatch(/^Loading .+…$/);
  });
});
