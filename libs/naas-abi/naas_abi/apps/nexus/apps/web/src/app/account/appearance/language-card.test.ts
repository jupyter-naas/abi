// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { clearCookies } from '@/i18n/testing';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { clearViewFlag } from '@/lib/view-flag';
import { navigation } from '@/lib/view-model';
import { useAuthStore, type User } from '@/stores/auth';
import { createElement } from 'react';
import { CATALOG_LANGUAGES } from '@/i18n/config';
import { LanguagesProvider } from '@/i18n/languages';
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

const field = () => mounted!.host.querySelector<HTMLSelectElement>('select#account-language')!;
const options = () => [...field().options].map((o) => [o.value, o.textContent?.trim()]);
const choose = (value: string) => mounted!.select(field(), value);
const settle = async () => {
  for (let i = 0; i < 6; i += 1) await mounted!.flush();
};

/** A saved choice ends with the page's reload. */
const reloaded = () => mounted!.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));

describe('Account › Appearance › Language (D5, #2186)', () => {
  it('offers Not set, then every language in one select, by its own name, Not set being the default', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    expect(mounted.host.textContent).toContain('Language');
    expect(options().slice(0, 3)).toEqual([
      ['', 'Not set'],
      ['en', 'English'],
      ['fr', 'Français'],
    ]);
    expect(field().value).toBe('');
  });

  it('offers and saves a language an administrator added (#2193)', async () => {
    const languages = [
      { code: 'en', name: 'English' },
      { code: 'it', name: 'Italiano' },
    ];
    const card = createElement(LanguageCard, { pseudoEnabled: false });
    mounted = await mount(LanguagesProvider, { languages, children: card });
    expect(options()).toEqual([['', 'Not set'], ['en', 'English'], ['it', 'Italiano']]);
    await choose('it');
    await reloaded();
    expect(patches).toEqual([{ language: 'it' }]);
    expect(document.cookie).toContain('nexus-language=it');
  });

  it('is named in English beside its translation, so a language one does not read can be left', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false }, { locale: 'fr' });
    expect(mounted.host.querySelector('span[lang="en"]')?.textContent).toBe('Language');
    // The choices are not translated: English reads English in every language.
    expect(options()).toContainEqual(['en', 'English']);
    await mounted.unmount();

    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    expect(mounted.host.querySelector('span[lang="en"]')).toBeNull();
  });

  it('writes each language in its own script', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    expect(options().slice(1)).toEqual(CATALOG_LANGUAGES.map(({ code, name }) => [code, name]));
    expect(options()).toContainEqual(['ja', '日本語']);
  });

  it('selects the language the account holds', async () => {
    useAuthStore.setState({ user: { ...ada, language: 'fr' } });
    mounted = await mount(LanguageCard, { pseudoEnabled: false }, { locale: 'fr' });
    expect(mounted.host.textContent).toContain('Langue');
    expect(field().value).toBe('fr');
    expect(options()[0]).toEqual(['', 'Non définie']);
  });

  it('saves a choice to the account and the cookie, then reloads the page', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    await choose('fr');
    await reloaded();

    expect(patches).toEqual([{ language: 'fr' }]);
    expect(document.cookie).toContain('nexus-language=fr');
    expect(useAuthStore.getState().user?.language).toBe('fr');
    // The person's language is a cookie, never cached: no save stamp for the server's cache.
    expect(document.cookie).not.toContain('nexus-language-saved');
  });

  it('does not reload until the API answered OK, and says so when it did not', async () => {
    accepted = false;
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    await choose('fr');
    await mounted.waitFor(() => {
      expect(patches).toHaveLength(1);
      expect(field().disabled).toBe(false);
    });

    expect(reload).not.toHaveBeenCalled();
    expect(document.cookie).not.toContain('nexus-language=fr');
    expect(useAuthStore.getState().user?.language).toBeUndefined();
  });

  it('goes back to Not set: the account is cleared (an empty string), the cookie too, then reload', async () => {
    useAuthStore.setState({ user: { ...ada, language: 'fr' } });
    document.cookie = 'nexus-language=fr; Path=/';
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    await choose('');
    await reloaded();

    expect(patches).toEqual([{ language: '' }]);
    expect(document.cookie).not.toContain('nexus-language=fr');
    expect(useAuthStore.getState().user?.language).toBeNull();
  });

  it('does nothing for the choice already in use', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    await choose('');
    await settle();
    expect(patches).toEqual([]);
    expect(reload).not.toHaveBeenCalled();
  });

  it('offers the pseudo-languages in development only, and never saves them to the account', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: true });
    expect(options().slice(-2)).toEqual([
      ['en-XA', 'Pseudo-language (development)'],
      ['ar-XB', 'Mirrored pseudo-language, right to left (development)'],
    ]);
    await choose('en-XA');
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
    await choose('fr');
    await settle();
    expect(patches).toEqual([]);
  });
});
