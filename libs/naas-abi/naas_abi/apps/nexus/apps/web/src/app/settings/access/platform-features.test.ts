// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { FeatureAccessApi } from '@/app/workspace/[workspaceId]/settings/features/feature-access-api';
import type { FeatureAccessState, FeatureRow } from '@/app/workspace/[workspaceId]/settings/features/feature-access-model';
import { PlatformFeatures } from './platform-features';

const row = (key: string, label: string, choice: 'everyone' | 'nobody'): FeatureRow =>
  ({
    key,
    label,
    choice,
    principals: [],
    policy: null,
    hand_edited: false,
    offered: true,
    held: true,
    editable: true,
    reason: null,
    also: [],
  }) as FeatureRow;

const ACCESS = { id: 'pol_platform', name: 'Platform access', owner_scope: 'abi:' };
const state = (rows: FeatureRow[]): FeatureAccessState =>
  ({
    workspace_id: 'abi:',
    scope: 'abi:',
    access_policy: ACCESS,
    policy: ACCESS,
    policies: [ACCESS],
    members_group: null,
    can: { create: true, attach: true, detach: true, widen: true },
    features: rows,
  }) as FeatureAccessState;

const BEFORE = state([row('chat', 'Chat', 'everyone'), row('sheets', 'Sheets', 'nobody'), row('vectors', 'Vectors', 'nobody')]);

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('Platform › Access › Features, the platform picked', () => {
  it('lists every feature, offered or not, and offers one at once', async () => {
    const save = vi.fn(async () => state([row('chat', 'Chat', 'everyone'), row('sheets', 'Sheets', 'everyone'), row('vectors', 'Vectors', 'nobody')]));
    const api = { read: vi.fn(async () => BEFORE), save } as unknown as FeatureAccessApi;
    mounted = await mount(PlatformFeatures, { api });
    await mounted.flush();
    expect(api.read).toHaveBeenCalledWith('platform');
    expect(mounted.host.textContent).toContain('3 features');
    const box = (key: string) => mounted!.host.querySelector<HTMLInputElement>(`[data-offered="${key}"]`)!;
    expect(box('chat').checked).toBe(true);
    expect(box('sheets').checked).toBe(false);
    await mounted.click(box('sheets'));
    await mounted.flush();
    expect(save).toHaveBeenCalledWith('platform', [{ feature: 'sheets', choice: 'everyone', principals: [] }]);
    expect(box('sheets').checked).toBe(true);
    expect(mounted.host.querySelector('[data-platform-features-notice]')?.textContent).toBe('1 feature offered.');
  });

  it('edits what a new organization starts offering, new organizations picked', async () => {
    const outside = { ...row('sheets', 'Sheets', 'nobody'), offered: false } as FeatureRow;
    const save = vi.fn(async () => state([row('chat', 'Chat', 'nobody'), outside]));
    const api = { read: vi.fn(async () => state([row('chat', 'Chat', 'everyone'), outside])), save } as unknown as FeatureAccessApi;
    mounted = await mount(PlatformFeatures, { api, target: 'new-organizations' });
    await mounted.flush();
    expect(api.read).toHaveBeenCalledWith('new-organizations');
    expect(mounted.host.textContent).toContain('copied once when it is made');
    expect(mounted.host.querySelector('[data-feature="sheets"]')?.textContent).toContain(
      'The platform does not offer it'
    );
    await mounted.click(mounted.host.querySelector('[data-offered="chat"]'));
    await mounted.flush();
    expect(save).toHaveBeenCalledWith('new-organizations', [{ feature: 'chat', choice: 'nobody', principals: [] }]);
  });

  it("links a feature to its page under Features for new organizations, not for the platform (#1911, #1913)", async () => {
    const rows = [
      row('chat', 'Chat', 'everyone'),
      row('datasets', 'Datasets', 'everyone'),
      row('vectors', 'Vectors', 'nobody'),
      row('graph', 'Graph', 'everyone'),
    ];
    const configure = (key: string) =>
      mounted!.host.querySelector(`[data-feature="${key}"] [data-action="configure"]`)?.getAttribute('href') ?? null;
    const api = { read: vi.fn(async () => state(rows)), save: vi.fn() } as unknown as FeatureAccessApi;

    mounted = await mount(PlatformFeatures, { api, target: 'new-organizations' });
    await mounted.flush();
    expect(configure('datasets')).toBe('/settings/features/datasets?org=new-organizations');
    expect(configure('vectors')).toBe('/settings/features/vectors?org=new-organizations');
    // Chat's page is Models (#1913); a feature with no page links nowhere.
    expect(configure('chat')).toBe('/settings/features/models?org=new-organizations');
    expect(configure('graph')).toBeNull();
    await mounted.unmount();

    // The platform's own offer ("Platform access") names no namespace or collection.
    mounted = await mount(PlatformFeatures, { api });
    await mounted.flush();
    expect(configure('datasets')).toBeNull();
  });
});
