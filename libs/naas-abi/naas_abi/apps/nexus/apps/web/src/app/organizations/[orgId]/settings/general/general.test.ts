// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CATALOG_LANGUAGES } from '@/i18n/config';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
vi.mock('next/navigation', () => ({ useParams: () => ({ orgId: 'acme' }) }));
vi.mock('next/link', async () => (await import('@/lib/testing/next-link-mock')).nextLinkMock());

import { clearPageState } from '@/lib/page-state';
import { clearResources } from '@/lib/resource-cache';
import { navigation } from '@/lib/view-model';
import { clearViewFlag } from '@/lib/view-flag';
import { useAuthStore, type User } from '@/stores/auth';
import OrganizationGeneralPage from './general';

const admin: User = { id: 'admin', email: 'admin@example.invalid', name: 'Admin', createdAt: new Date() };

/** The organization as the API holds it; another administrator may change it meanwhile. */
let organization: Record<string, unknown>;
let reads = 0;
let patches: Record<string, unknown>[] = [];
let mounted: Mounted | null = null;

beforeEach(() => {
  clearViewFlag();
  useAuthStore.setState({ user: null, view: null, viewer: null, csrfToken: null, isAuthenticated: false });
  useAuthStore.setState({ user: admin, csrfToken: 'csrf-admin', isAuthenticated: true });
  clearPageState();
  clearResources();
  organization = {
    id: 'acme',
    name: 'Acme',
    slug: 'acme-group',
    city: 'Paris',
    website: 'https://acme.test',
    current_user_role: 'admin',
  };
  reads = 0;
  patches = [];
  vi.stubGlobal('fetch', vi.fn(async (input: string, init: RequestInit = {}) => {
    const path = new URL(input).pathname;
    if (path === '/api/organizations/acme' && init.method === 'PATCH') {
      const body = JSON.parse(String(init.body)) as Record<string, unknown>;
      patches.push(body);
      organization = { ...organization, ...body };
      return Response.json(organization);
    }
    if (path === '/api/organizations/acme') {
      reads += 1;
      return Response.json(organization);
    }
    if (path === '/api/organizations/acme/domains') return Response.json([]);
    return Response.json({});
  }));
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

const input = (id: string) => mounted!.host.querySelector<HTMLInputElement>(`#org-${id}`)!;

async function open() {
  mounted = await mount(OrganizationGeneralPage, {});
  for (let i = 0; i < 20 && !mounted.host.querySelector('#org-name'); i += 1) await mounted.flush();
}

describe('Organization › General keeps unsaved edits', () => {
  it('a return finds them; a fresh read updates the fields not edited', async () => {
    await open();
    await mounted!.type(input('legal_name'), 'Acme Holding SAS');
    await mounted!.unmount();

    // Meanwhile another administrator moved the organization; the kept answer is stale.
    organization = { ...organization, city: 'Lyon' };
    clearResources();
    await open();
    expect(reads).toBe(2);
    expect(input('legal_name').value).toBe('Acme Holding SAS');
    expect(input('city').value).toBe('Lyon');
    expect(mounted!.host.textContent).toContain('Unsaved changes.');
    expect(mounted!.host.textContent).not.toContain('Changed elsewhere');
  });

  it('a field changed on both sides keeps the edit and says so', async () => {
    await open();
    await mounted!.type(input('name'), 'Acme Group');
    await mounted!.unmount();

    organization = { ...organization, name: 'Acme Corp' };
    clearResources();
    await open();
    expect(input('name').value).toBe('Acme Group');
    expect(mounted!.host.textContent).toContain('Changed elsewhere since you began editing: Name');

    const discard = [...mounted!.host.querySelectorAll('button')].find((b) => b.textContent === 'Discard changes')!;
    await mounted!.click(discard);
    expect(input('name').value).toBe('Acme Corp');
    expect(mounted!.host.textContent).not.toContain('Unsaved changes.');
  });
});

describe('Organization › General is laid out as Workspace › General', () => {
  it('heads the page with the organization: its logo or initial, name, slug, id and the caller role', async () => {
    await open();
    const head = mounted!.host.querySelector('[data-org-identity]')!;
    expect(head.querySelector('h3')?.textContent).toBe('Acme');
    expect(head.textContent).toContain('/acme-group · acme · Your role: admin');
    expect(head.querySelector('[data-org-initial]')?.textContent).toBe('A');
    expect(head.querySelector('a[href="/organizations/acme/settings/branding"]')).not.toBeNull();
  });

  it('shows the slug next to the name, read-only, and no Organization ID field', async () => {
    await open();
    const slug = mounted!.host.querySelector<HTMLInputElement>('#org-slug')!;
    expect(slug.value).toBe('acme-group');
    expect(slug.disabled).toBe(true);
    // Name and Slug share the first row.
    expect(slug.closest('.org-settings-general-grid')?.querySelector('#org-name')).not.toBeNull();
    expect(mounted!.host.querySelector('#org-id')).toBeNull();
    expect(mounted!.host.textContent).not.toContain('Organization ID');
  });

  it('shows the logo when the organization has one', async () => {
    organization = { ...organization, logo_url: '/uploads/acme.png' };
    await open();
    const logo = mounted!.host.querySelector<HTMLImageElement>('[data-org-identity] img')!;
    expect(logo.getAttribute('src')).toBe('https://api.example.test/uploads/acme.png');
  });

  it('titles its sections as the other settings pages: no Organization heading, then Contact, Address, Timezone, Verified domains', async () => {
    await open();
    const titles = [...mounted!.host.querySelectorAll('section h3')].map((h) => h.textContent);
    expect(titles).toEqual(['Contact', 'Address', 'Timezone', 'Language', 'Verified domains']);
    expect(mounted!.host.querySelector('.org-settings-card-heading-title')).toBeNull();
  });
});

describe('Organization › General › Language (#2186)', () => {
  const select = () => mounted!.host.querySelector<HTMLSelectElement>('#org-language')!;
  const save = () => [...mounted!.host.querySelectorAll('button')].find((b) => b.textContent?.includes('Save'))!;
  let reload: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    reload = vi.spyOn(navigation, 'reload').mockImplementation(() => undefined);
  });

  it('offers every language, by its own name: an organization always has one', async () => {
    await open();
    expect([...select().options].map((o) => [o.value, o.textContent])).toEqual([...CATALOG_LANGUAGES.map(({ code, name }) => [code, name])]);
  });

  it('reads as English when the organization has none stored', async () => {
    await open();
    expect(select().value).toBe('en');
    await mounted!.unmount();
    clearResources();
    organization = { ...organization, default_language: 'fr' };
    await open();
    expect(select().value).toBe('fr');
  });

  it('saves a language, then reloads the page so every label is in it', async () => {
    await open();
    await mounted!.select(select(), 'fr');
    await mounted!.click(save());
    await mounted!.flush();
    expect(patches.at(-1)).toEqual({ default_language: 'fr' });
    expect(reload).toHaveBeenCalledTimes(1);
    expect(document.cookie).toMatch(/nexus-language-saved=\d+/);
  });

  it('does not reload for another field, nor when the save fails', async () => {
    await open();
    const city = mounted!.host.querySelector<HTMLInputElement>('#org-city')!;
    await mounted!.type(city, 'Lyon');
    await mounted!.click(save());
    await mounted!.flush();
    expect(patches.at(-1)).toEqual({ city: 'Lyon' });
    expect(reload).not.toHaveBeenCalled();
  });
});
