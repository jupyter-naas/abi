// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const state = vi.hoisted(() => ({ accessReads: 0 }));

vi.mock('next/navigation', () => ({
  usePathname: () => '/settings/general',
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));
vi.mock('@/hooks/use-is-mobile', () => ({ useIsMobile: () => true }));
vi.mock('@/hooks/use-dev-route-warmup', () => ({ useDevRouteWarmup: () => undefined }));
vi.mock('@/hooks/use-platform-settings-access', () => ({
  usePlatformSettingsAccess: () => {
    state.accessReads += 1;
    return { status: 'ready', actions: {}, retry: () => undefined };
  },
}));
vi.mock('@/contexts/tenant-context', () => ({
  useTenant: () => ({}),
  useTenantStatus: () => ({ loaded: true }),
}));

import { createElement } from 'react';
import { PlatformSettingsLayout } from './platform-settings-layout';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('Platform settings on a phone (#2100)', () => {
  it('show the desktop-only gate, and read nothing of the platform', async () => {
    mounted = await mount(PlatformSettingsLayout, { children: createElement('p', null, 'GENERAL PAGE') });
    await mounted.flush();
    const text = mounted.host.textContent ?? '';
    expect(text).toContain('Open Nexus on a larger screen to use Platform settings');
    expect(text).not.toContain('GENERAL PAGE');
    expect(mounted.host.querySelector('nav')).toBeNull();
    expect(state.accessReads).toBe(0);
  });
});
