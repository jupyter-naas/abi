// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { clearCookies } from '@/i18n/testing';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { clearViewFlag } from '@/lib/view-flag';
import { navigation } from '@/lib/view-model';
import { useAuthStore, type User } from '@/stores/auth';
import { LanguageCard } from './language-card';

const ada: User = { id: 'ada', email: 'ada@example.invalid', name: 'Ada', createdAt: new Date() };

let mounted: Mounted | null = null;
let patches: Record<string, unknown>[] = [];
let accepted = true;
let reload: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  clearViewFlag();
  clearCookies();
  accepted = true;
  useAuthStore.setState({ user: ada, view: null, viewer: null, csrfToken: 'csrf-ada', isAuthenticated: true });
  patches = [];
  reload = vi.spyOn(navigation, 'reload').mockImplementation(() => undefined);
  vi.stubGlobal('fetch', vi.fn(async (input: string, init: RequestInit = {}) => {
    const path = new URL(input).pathname;
    if (path === '/api/auth/me' && init.method === 'PATCH') {
      const body = JSON.parse(String(init.body)) as Record<string, unknown>;
      patches.push(body);
      return accepted ? Response.json({ ...ada, ...body }) : new Response('no', { status: 500 });
    }
    return Response.json({});
  }));
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
  reload.mockRestore();
  clearCookies();
});

const options = () => [...mounted!.host.querySelectorAll<HTMLButtonElement>('[role="radio"]')];
const option = (code: string) => mounted!.host.querySelector<HTMLButtonElement>(`[data-language="${code}"]`)!;
const settle = async () => {
  for (let i = 0; i < 6; i += 1) await mounted!.flush();
};

describe('Account › Appearance › Language (D5, #2186)', () => {
  it('offers Not set, English and Français, by their own names, Not set being the default', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    expect(mounted.host.textContent).toContain('Language');
    expect(options().map((o) => [o.dataset.language, o.textContent?.trim()])).toEqual([
      ['none', 'Not set'],
      ['en', 'ENEnglish'],
      ['fr', 'FRFrançais'],
    ]);
    expect(option('none').getAttribute('aria-checked')).toBe('true');
    expect(option('en').getAttribute('aria-checked')).toBe('false');
    expect(option('fr').getAttribute('aria-checked')).toBe('false');
  });

  it('selects the language the account holds', async () => {
    useAuthStore.setState({ user: { ...ada, language: 'fr' } });
    mounted = await mount(LanguageCard, { pseudoEnabled: false }, { locale: 'fr' });
    expect(mounted.host.textContent).toContain('Langue');
    expect(option('fr').getAttribute('aria-checked')).toBe('true');
    expect(option('none').getAttribute('aria-checked')).toBe('false');
    expect(option('none').textContent).toContain('Non définie');
  });

  it('saves a choice to the account and the cookie, then reloads the page', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    await mounted.click(option('fr'));
    await settle();

    expect(patches).toEqual([{ language: 'fr' }]);
    expect(document.cookie).toContain('nexus-language=fr');
    expect(useAuthStore.getState().user?.language).toBe('fr');
    // The person's language is a cookie, never cached: no save stamp for the server's cache.
    expect(document.cookie).not.toContain('nexus-language-saved');
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('does not reload until the API answered OK, and says so when it did not', async () => {
    accepted = false;
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    await mounted.click(option('fr'));
    await settle();

    expect(reload).not.toHaveBeenCalled();
    expect(document.cookie).not.toContain('nexus-language=fr');
    expect(useAuthStore.getState().user?.language).toBeUndefined();
    expect(option('fr').disabled).toBe(false);
  });

  it('goes back to Not set: the account is cleared (an empty string), the cookie too, then reload', async () => {
    useAuthStore.setState({ user: { ...ada, language: 'fr' } });
    document.cookie = 'nexus-language=fr; Path=/';
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    await mounted.click(option('none'));
    await settle();

    expect(patches).toEqual([{ language: '' }]);
    expect(document.cookie).not.toContain('nexus-language=fr');
    expect(useAuthStore.getState().user?.language).toBeNull();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('does nothing for the choice already in use', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    await mounted.click(option('none'));
    await settle();
    expect(patches).toEqual([]);
    expect(reload).not.toHaveBeenCalled();
  });

  it('offers the pseudo-language in development only, and never saves it to the account', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: true });
    expect(option('en-XA').textContent).toContain('Pseudo-language');
    await mounted.click(option('en-XA'));
    await settle();
    expect(document.cookie).toContain('nexus-language=en-XA');
    expect(patches).toEqual([]);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('keeps a view read-only: the cookie only, nothing saved', async () => {
    useAuthStore.setState({
      view: {
        person: { id: 'p', name: 'P' },
        workspace: { id: 'w', name: 'W' },
        ends_at: new Date(Date.now() + 600_000).toISOString(),
        groups_from: null,
      } as never,
      viewer: ada,
    });
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    await mounted.click(option('fr'));
    await settle();
    expect(patches).toEqual([]);
  });
});
