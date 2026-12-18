// @vitest-environment jsdom
/**
 * A workspace feature opens with a loading state (#2063): the workspace's `loading.tsx`, which
 * Next shows at once when another feature is opened. Not one per feature: a feature's own
 * `loading.tsx` would also replace its page on every move inside it (a chat thread, a graph tab).
 */
import { existsSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import WorkspaceFeatureLoading from './loading';

// Settings is a shell of its own, with its own loading state for its pages.
const OWN_LOADING = new Set(['settings']);
const features = readdirSync(__dirname).filter((name) => statSync(join(__dirname, name)).isDirectory());

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('workspace feature loading (#2063)', () => {
  it('says the next feature is loading', async () => {
    mounted = await mount(WorkspaceFeatureLoading, {});
    const state = mounted.host.querySelector('[data-feature-loading] [role="status"]');
    expect(state?.getAttribute('aria-busy')).toBe('true');
    expect(state?.textContent).toBe('Loading…');
  });

  it.each(features.filter((name) => !OWN_LOADING.has(name)))('%s has no loading state of its own', (feature) => {
    expect(existsSync(join(__dirname, feature, 'loading.tsx'))).toBe(false);
  });
});
