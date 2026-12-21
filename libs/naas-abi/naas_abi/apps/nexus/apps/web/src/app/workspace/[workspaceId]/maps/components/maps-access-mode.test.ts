// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { testTranslator } from '@/i18n/testing';
import type { MapsAccessMode } from '../lib/permissions-api';

const api = vi.hoisted(() => ({ mode: vi.fn(), setMode: vi.fn() }));
vi.mock('../lib/permissions-api', () => ({ mapsPermissionsApi: api }));

import { MapsAccessModePanel, modeSummary } from './maps-access-mode';

const EVERY: MapsAccessMode = {
  workspace_id: 'ws-1',
  layout: { every: true, used: ['quakes', 'storms'], seeds: ['quakes', 'storms'] },
  basemap: { every: true, used: ['roads'], seeds: ['roads', 'satellite'] },
};

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.clearAllMocks();
});

const radio = (m: Mounted, kind: string, mode: string) =>
  m.host.querySelector(`[data-mode-kind="${kind}"] input[data-mode="${mode}"]`) as HTMLInputElement;

describe('Maps access mode', () => {
  it('names the feeds used now, and says what that means', async () => {
    const named = { ...EVERY, layout: { ...EVERY.layout, every: false } };
    api.mode.mockResolvedValue(EVERY);
    api.setMode.mockResolvedValue(named);
    mounted = await mount(MapsAccessModePanel, { workspaceId: 'ws-1', canEdit: true });
    await mounted.flush();
    expect(radio(mounted, 'layout', 'every').checked).toBe(true);
    await mounted.click(radio(mounted, 'layout', 'named'));
    await mounted.flush();
    expect(api.setMode).toHaveBeenCalledWith('ws-1', 'layout', false);
    expect(mounted.host.querySelector('[data-mode-summary="layout"]')?.textContent).toBe(
      '2 of 2 feeds of the deployment, by name: one added later is not given',
    );
  });

  it('says what IAM refused, and shows nothing for a workspace with no allow-list', async () => {
    api.mode.mockResolvedValue(EVERY);
    api.setMode.mockRejectedValue(new Error('Only the platform admin gives this'));
    mounted = await mount(MapsAccessModePanel, { workspaceId: 'ws-1', canEdit: true });
    await mounted.flush();
    await mounted.click(radio(mounted, 'basemap', 'named'));
    await mounted.flush();
    expect(mounted.host.querySelector('[role="alert"]')?.textContent).toBe('Only the platform admin gives this');
    await mounted.unmount();

    api.mode.mockResolvedValue(null);
    mounted = await mount(MapsAccessModePanel, { workspaceId: 'ws-1', canEdit: true });
    await mounted.flush();
    expect(mounted.host.querySelector('[data-maps-access-mode]')).toBeNull();
  });

  it('sums up each choice', () => {
    const m = modeSummary(EVERY.basemap, 'basemap');
    expect(testTranslator('en')(m.key as never, m.values as never)).toBe('Every basemap of the deployment, the ones added later too');
  });
});
