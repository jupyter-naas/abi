// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { clearViewFlag } from '@/lib/view-flag';
import { useAuthStore, type User } from '@/stores/auth';
import { LanguageCard } from './language-card';

const ada: User = { id: 'ada', email: 'ada@example.invalid', name: 'Ada', createdAt: new Date() };

let mounted: Mounted | null = null;
let patches: Record<string, unknown>[] = [];

function clearCookies() {
  for (const part of document.cookie.split(';')) {
    const name = part.split('=')[0].trim();
    if (name) document.cookie = `${name}=; Path=/; Max-Age=0`;
  }
}

beforeEach(() => {
  clearViewFlag();
  clearCookies();
  useAuthStore.setState({ user: ada, view: null, viewer: null, csrfToken: 'csrf-ada', isAuthenticated: true });
  patches = [];
  vi.stubGlobal('fetch', vi.fn(async (input: string, init: RequestInit = {}) => {
    const path = new URL(input).pathname;
    if (path === '/api/auth/me' && init.method === 'PATCH') {
      const body = JSON.parse(String(init.body)) as Record<string, unknown>;
      patches.push(body);
      return Response.json({ ...ada, ...body });
    }
    return Response.json({});
  }));
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
  clearCookies();
});

const options = () => [...mounted!.host.querySelectorAll<HTMLButtonElement>('[role="radio"]')];
const option = (code: string) => mounted!.host.querySelector<HTMLButtonElement>(`[data-language="${code}"]`)!;

describe('Account › Appearance › Language (D5)', () => {
  it('offers English and Français, by their own names, the language in use selected', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    expect(mounted.host.textContent).toContain('Language');
    expect(options().map((o) => [o.dataset.language, o.textContent?.trim()])).toEqual([
      ['en', 'ENEnglish'],
      ['fr', 'FRFrançais'],
    ]);
    expect(option('en').getAttribute('aria-checked')).toBe('true');
    expect(option('fr').getAttribute('aria-checked')).toBe('false');
  });

  it('reads in French when the page is French', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false }, { locale: 'fr' });
    expect(mounted.host.textContent).toContain('Langue');
    expect(option('fr').getAttribute('aria-checked')).toBe('true');
  });

  it('applies a choice at once (the cookie) and saves it to the account', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    const changed = vi.fn();
    window.addEventListener('nexus-locale-inputs-changed', changed);
    await mounted.click(option('fr'));
    for (let i = 0; i < 5 && patches.length === 0; i += 1) await mounted.flush();
    await mounted.flush();
    window.removeEventListener('nexus-locale-inputs-changed', changed);

    expect(document.cookie).toContain('nexus-language=fr');
    expect(changed).toHaveBeenCalledTimes(1);
    expect(patches).toEqual([{ language: 'fr' }]);
    expect(useAuthStore.getState().user?.language).toBe('fr');
  });

  it('does nothing for the language already in use', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: false });
    await mounted.click(option('en'));
    await mounted.flush();
    expect(patches).toEqual([]);
    expect(document.cookie).not.toContain('nexus-language');
  });

  it('offers the pseudo-language in development only, and never saves it to the account', async () => {
    mounted = await mount(LanguageCard, { pseudoEnabled: true });
    expect(option('en-XA').textContent).toContain('Pseudo-language');
    await mounted.click(option('en-XA'));
    await mounted.flush();
    expect(document.cookie).toContain('nexus-language=en-XA');
    expect(patches).toEqual([]);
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
    for (let i = 0; i < 5; i += 1) await mounted.flush();
    expect(patches).toEqual([]);
  });
});
