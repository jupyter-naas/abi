// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
// What the caller may do at the platform (GET /api/iam/admin/access): a test says.
const access = vi.hoisted(() => ({ actions: {} as Record<string, boolean> }));
vi.mock('@/hooks/use-platform-settings-access', () => ({
  usePlatformSettingsAccess: () => ({ status: 'ready', actions: access.actions, retry: () => undefined }),
}));
// The app's tenant (shell colors, sign-in page): read again after a save.
const tenant = vi.hoisted(() => ({ reload: null as unknown as ReturnType<typeof import('vitest').vi.fn> }));
vi.mock('@/contexts/tenant-context', async (original) => ({
  ...(await original<typeof import('@/contexts/tenant-context')>()),
  useTenantStatus: () => ({ loaded: true, reload: tenant.reload }),
}));

import { clearPageState } from '@/lib/page-state';
import { clearViewFlag } from '@/lib/view-flag';
import { useAuthStore, type User } from '@/stores/auth';
import PlatformGeneralPage from './general';

let site: Record<string, unknown>;
let mounted: Mounted | null = null;
let calls: { method: string; url: string; body: unknown }[];

const root: User = { id: 'root', email: 'root@example.invalid', name: 'Root', createdAt: new Date() };

beforeEach(() => {
  clearViewFlag();
  useAuthStore.setState({ user: null, view: null, viewer: null, csrfToken: null, isAuthenticated: false });
  useAuthStore.setState({ user: root, csrfToken: 'csrf-root', isAuthenticated: true });
  clearPageState();
  access.actions = { 'nexus:ReadSystem': true, 'nexus:UpdatePlatformColors': true };
  tenant.reload = vi.fn(async () => undefined);
  site = {
    name: 'Bob',
    tab_title: 'Bob platform',
    primary_color: '#22c55e',
    accent_color: '#16a34a',
    configured_primary_color: '#22c55e',
    configured_accent_color: '#16a34a',
    colors_customized: false,
    background_color: '#000000',
    login_card_max_width: '420px',
    login_card_padding: '32px',
    login_card_color: '#111111',
    login_input_color: '#222222',
    login_border_radius: '0',
    show_terms_footer: true,
    show_powered_by: false,
  };
  calls = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? 'GET').toUpperCase();
      const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined;
      calls.push({ method, url, body });
      if (url.endsWith('/api/tenant/colors') && method === 'PUT') {
        site = { ...site, ...(body as object), colors_customized: true };
      } else if (url.endsWith('/api/tenant/colors') && method === 'DELETE') {
        site = {
          ...site,
          primary_color: site.configured_primary_color,
          accent_color: site.configured_accent_color,
          colors_customized: false,
        };
      }
      return Response.json(site);
    })
  );
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

async function open() {
  mounted = await mount(PlatformGeneralPage, {});
  for (let i = 0; i < 10 && !mounted.host.querySelector('[data-platform-identity]'); i += 1) await mounted.flush();
  return mounted;
}

const save = (m: Mounted) => m.host.querySelector<HTMLButtonElement>('button.org-settings-primary-button');
const choice = (m: Mounted, which: 'primary' | 'accent', color: string) =>
  m.host.querySelector<HTMLButtonElement>(`[data-platform-colors="${which}"] button[data-color-choice="${color}"]`);
const draftBar = (m: Mounted) => m.host.querySelector('.org-settings-general-draft[role="status"]');
const writes = () => calls.filter((c) => c.method !== 'GET');

/** Save, then wait for the request and its answer to land. */
async function saveAndSettle(m: Mounted) {
  await m.click(save(m));
  // The request goes through authFetch (session, CSRF): it may take more than a few ticks.
  await vi.waitFor(
    async () => {
      await m.flush();
      expect(tenant.reload).toHaveBeenCalled();
    },
    { timeout: 5000, interval: 10 }
  );
  await m.flush();
}

describe('Platform › General is laid out as Organization › General', () => {
  it('heads the page with the platform: its logo or initial, name, address and what it is', async () => {
    const m = await open();
    const head = m.host.querySelector('[data-platform-identity]')!;
    expect(head.querySelector('h3')?.textContent).toBe('Bob');
    expect(head.querySelector('[data-platform-initial]')?.textContent).toBe('B');
    expect(head.textContent).toContain('Shared by every organization');
    expect(head.textContent).toContain('tenant:');
  });

  it('shows the square logo when the platform has one', async () => {
    site = { ...site, logo_url: 'https://cdn.example.test/logo.png' };
    const m = await open();
    expect(m.host.querySelector('[data-platform-identity] img')?.getAttribute('src')).toBe(
      'https://cdn.example.test/logo.png'
    );
  });

  it('titles its sections as the other settings pages, Colors first', async () => {
    const m = await open();
    expect([...m.host.querySelectorAll('section h3')].map((h) => h.textContent)).toEqual([
      'Colors',
      'Site identity',
      'Default logo',
      'Sign-in page',
      'Addresses',
    ]);
    expect(m.host.querySelector('.org-settings-card-heading-title')).toBeNull();
  });

  it('shows the domain and the ontology namespace, read-only', async () => {
    site = { ...site, domain: 'example.org', ontology_namespace: 'https://ontology.example.org/' };
    const m = await open();
    const rows = [...m.host.querySelectorAll('.platform-general-row')];
    const value = (label: string) =>
      rows.find((r) => r.querySelector('dt')?.textContent?.startsWith(label))?.querySelector('dd');
    expect(value('Domain')?.textContent).toBe('example.org');
    expect(value('Ontology namespace')?.textContent).toBe('https://ontology.example.org/');
    const labels = rows.map((r) => r.querySelector('dt')?.firstChild?.textContent);
    expect(labels.indexOf('Ontology namespace')).toBe(labels.indexOf('API address') + 1);
    for (const label of ['Domain', 'Ontology namespace']) {
      const row = rows.find((r) => r.querySelector('dt')?.textContent?.startsWith(label));
      expect(row?.querySelector('input, textarea, select')).toBeNull();
    }
  });
});

describe('Platform › General › Colors', () => {
  it('keeps a change as a draft: Save faded until something changes, Discard drops it', async () => {
    const m = await open();
    expect(save(m)?.disabled).toBe(true);
    expect(draftBar(m)).toBeNull();
    expect(choice(m, 'primary', '#22c55e')?.getAttribute('aria-pressed')).toBe('true');

    await m.click(choice(m, 'primary', '#3b82f6'));
    expect(save(m)?.disabled).toBe(false);
    expect(draftBar(m)?.querySelector('.org-settings-general-draft-text')?.textContent).toBe('Unsaved changes.');
    expect(choice(m, 'primary', '#3b82f6')?.getAttribute('aria-pressed')).toBe('true');

    await m.click(draftBar(m)!.querySelector('button.org-settings-general-draft-discard'));
    expect(save(m)?.disabled).toBe(true);
    expect(draftBar(m)).toBeNull();
    expect(choice(m, 'primary', '#22c55e')?.getAttribute('aria-pressed')).toBe('true');
    expect(writes()).toEqual([]);
  });

  it('saves both colors, then the app reads the platform colors again', async () => {
    const m = await open();
    await m.click(choice(m, 'primary', '#3b82f6'));
    await m.click(choice(m, 'accent', '#9333ea'));
    await saveAndSettle(m);

    expect(writes()).toEqual([
      {
        method: 'PUT',
        url: 'https://api.example.test/api/tenant/colors',
        body: { primary_color: '#3b82f6', accent_color: '#9333ea' },
      },
    ]);
    expect(tenant.reload).toHaveBeenCalledTimes(1);
    expect(draftBar(m)).toBeNull();
    expect(save(m)?.disabled).toBe(true);
    expect(choice(m, 'accent', '#9333ea')?.getAttribute('aria-pressed')).toBe('true');
  });

  it('offers only accents that read on white, and a darker one for a pale accent in force', async () => {
    site = { ...site, accent_color: '#a855f7', colors_customized: true };
    const m = await open();
    expect(choice(m, 'accent', '#a855f7')).toBeNull();
    expect(choice(m, 'accent', '#9333ea')).not.toBeNull();
    const alert = m.host.querySelector('[data-platform-colors="accent"] [data-accent-too-light]');
    expect(alert?.getAttribute('data-accent-too-light')).toBe('#a855f7');
    const use = m.host.querySelector<HTMLButtonElement>('[data-platform-colors="accent"] button[data-accent-suggestion]')!;
    const suggestion = use.getAttribute('data-accent-suggestion')!;
    await m.click(use);
    await saveAndSettle(m);
    expect(writes()).toEqual([
      {
        method: 'PUT',
        url: 'https://api.example.test/api/tenant/colors',
        body: { primary_color: site.primary_color, accent_color: suggestion },
      },
    ]);
  });

  it("resets to the configuration's colors with the page's Save", async () => {
    site = { ...site, primary_color: '#3b82f6', accent_color: '#a855f7', colors_customized: true };
    const m = await open();
    const reset = m.host.querySelector<HTMLButtonElement>('button[data-action="reset-colors"]')!;
    expect(reset.disabled).toBe(false);

    await m.click(reset);
    expect(choice(m, 'primary', '#22c55e')?.getAttribute('aria-pressed')).toBe('true');
    expect(save(m)?.disabled).toBe(false);
    await saveAndSettle(m);

    expect(writes()).toEqual([{ method: 'DELETE', url: 'https://api.example.test/api/tenant/colors', body: undefined }]);
    expect(tenant.reload).toHaveBeenCalledTimes(1);
    expect(m.host.querySelector<HTMLButtonElement>('button[data-action="reset-colors"]')?.disabled).toBe(true);
  });

  it('has nothing to reset while the configuration decides', async () => {
    const m = await open();
    expect(m.host.querySelector<HTMLButtonElement>('button[data-action="reset-colors"]')?.disabled).toBe(true);
  });

  it('a return finds the unsaved colors', async () => {
    let m = await open();
    await m.click(choice(m, 'primary', '#3b82f6'));
    await m.unmount();
    mounted = null;

    m = await open();
    expect(choice(m, 'primary', '#3b82f6')?.getAttribute('aria-pressed')).toBe('true');
    expect(draftBar(m)?.textContent).toContain('Unsaved changes.');
  });

  it('shows them read-only to who may not change them: no Save, no reset, choices disabled', async () => {
    access.actions = { 'nexus:ReadSystem': true, 'nexus:UpdatePlatformColors': false };
    const m = await open();
    expect(save(m)).toBeNull();
    expect(m.host.querySelector('button[data-action="reset-colors"]')).toBeNull();
    expect(choice(m, 'primary', '#3b82f6')?.disabled).toBe(true);
    expect(m.host.querySelector<HTMLInputElement>('[data-platform-colors="primary"] input[type="color"]')?.disabled).toBe(
      true
    );
  });
});
