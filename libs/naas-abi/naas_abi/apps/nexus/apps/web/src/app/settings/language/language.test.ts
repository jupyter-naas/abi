// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { clearCookies } from '@/i18n/testing';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
const router = vi.hoisted(() => ({ refresh: vi.fn() }));
vi.mock('next/navigation', () => ({
  useRouter: () => router,
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

import { clearPageState } from '@/lib/page-state';
import { clearViewFlag } from '@/lib/view-flag';
import { navigation } from '@/lib/view-model';
import { useAuthStore, type User } from '@/stores/auth';
import PlatformLanguagePage from './language';

const root: User = { id: 'root', email: 'root@example.invalid', name: 'Root', createdAt: new Date() };
const THEME = 'settings.platform.nav.items.theme';
const COUNT = 'settings.platform.language.count';

let languages: { code: string; name: string; added: boolean; revision: string | null }[];
let texts: Record<string, Record<string, string>>;
let refusal: Response | null;
let writes: { method: string; path: string; body: unknown }[];
let reload: ReturnType<typeof vi.spyOn>;
let mounted: Mounted | null = null;

beforeEach(() => {
  clearViewFlag();
  clearCookies();
  useAuthStore.setState({ user: root, view: null, viewer: null, csrfToken: 'csrf-root', isAuthenticated: true });
  clearPageState();
  window.history.replaceState(null, '', '/settings/language');
  languages = [
    { code: 'en', name: 'English', added: false, revision: null },
    { code: 'fr', name: 'Français', added: false, revision: '1-a' },
  ];
  texts = { fr: { [THEME]: 'Style' } };
  refusal = null;
  writes = [];
  router.refresh.mockClear();
  reload = vi.spyOn(navigation, 'reload').mockImplementation(() => undefined);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init: RequestInit = {}) => {
      const path = new URL(input).pathname;
      if (init.method === 'PUT' || init.method === 'POST') {
        const body = JSON.parse(String(init.body)) as { code: string; name: string };
        writes.push({ method: init.method, path, body });
        if (refusal) return refusal;
        if (init.method === 'POST') languages = [...languages, { ...body, added: true, revision: null }];
        return Response.json({});
      }
      const code = /^\/api\/languages\/([^/]+)\/texts$/.exec(path)?.[1];
      return Response.json(code ? { texts: texts[code] ?? {} } : { languages });
    }),
  );
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
  reload.mockRestore();
  clearCookies();
});

const $ = <T extends Element = HTMLElement>(selector: string) => document.querySelector<T>(selector);
const field = (code: string, key: string) => $<HTMLTextAreaElement>(`textarea[data-text="${code}:${key}"]`);
const button = (action: string) => $<HTMLButtonElement>(`button[data-action="${action}"]`);
const bar = () => $('.org-settings-general-draft');
const keys = () => [...document.querySelectorAll('tr[data-key]')].map((row) => row.getAttribute('data-key'));

async function settle(done: () => void) {
  await vi.waitFor(
    async () => {
      await mounted!.flush();
      done();
    },
    { timeout: 5000, interval: 10 },
  );
}

async function open(search = THEME, locale: 'en' | 'fr' = 'en') {
  window.history.replaceState(null, '', `/settings/language?q=${search}`);
  mounted = await mount(PlatformLanguagePage, {}, { locale });
  await settle(() => expect(keys().length).toBeGreaterThan(0));
}

async function leave(element: HTMLElement | null) {
  element?.focus();
  element?.blur();
  await mounted!.flush();
}

describe('Platform settings › Language (#2193)', () => {
  it('shows each text with its key, its section and one column per language', async () => {
    await open();
    expect(keys()).toEqual([THEME]);
    expect($('tr[data-key]')?.textContent).toContain('Platform settings');
    expect([...document.querySelectorAll('th')].map((th) => th.textContent)).toEqual(['Text', 'English', 'Français']);
    expect(field('en', THEME)?.value).toBe('Theme');
    expect(field('fr', THEME)?.value).toBe('Style');
    expect(button('save')?.disabled).toBe(true);
    expect(bar()).toBeNull();
  });

  it('pages the whole catalog', async () => {
    await open('');
    expect(keys()).toHaveLength(20);
    expect($('[data-field="rows-shown"]')?.textContent).toMatch(/of \d,\d{3}/);
  });

  it('saves the edits, then reloads the page in the new texts', async () => {
    await open();
    await mounted!.type(field('fr', THEME), 'Allure');
    expect(bar()?.textContent).toContain('1 unsaved change.');
    await mounted!.click(button('save'));
    await settle(() => expect(reload).toHaveBeenCalledTimes(1));
    expect(writes).toEqual([
      { method: 'PUT', path: '/api/languages/texts', body: { changes: [{ language: 'fr', key: THEME, text: 'Allure' }] } },
    ]);
    // The server reads the texts past its one-minute cache.
    expect(document.cookie).toContain('nexus-language-saved');
  });

  it('clearing a saved text brings the original back', async () => {
    await open();
    await mounted!.type(field('fr', THEME), '');
    await leave(field('fr', THEME));
    expect(field('fr', THEME)?.placeholder).toBe('Thème');
    await mounted!.click(button('save'));
    await settle(() => expect(writes).toHaveLength(1));
    expect(writes[0].body).toEqual({ changes: [{ language: 'fr', key: THEME, text: null }] });
  });

  it('an edit that changes nothing is dropped when the field is left', async () => {
    await open();
    await mounted!.type(field('en', THEME), '');
    await leave(field('en', THEME));
    expect(field('en', THEME)?.value).toBe('Theme');
    expect(bar()).toBeNull();
  });

  it('Discard brings the table back', async () => {
    await open();
    await mounted!.type(field('fr', THEME), 'Allure');
    await mounted!.click(button('discard'));
    expect(field('fr', THEME)?.value).toBe('Style');
    expect(bar()).toBeNull();
    expect(writes).toEqual([]);
  });

  it('says why a text cannot be saved, and does not save it', async () => {
    await open(COUNT);
    await mounted!.type(field('fr', COUNT), 'Des textes');
    expect(field('fr', COUNT)?.getAttribute('aria-invalid')).toBe('true');
    expect($('.platform-language-problem')?.textContent).toBe('Keep {count}.');
    expect(bar()?.textContent).toContain('1 text to fix.');
    expect(button('save')?.disabled).toBe(true);
  });

  it('shows the unsaved texts alone, whatever the filters', async () => {
    await open();
    await mounted!.type(field('fr', THEME), 'Allure');
    await mounted!.type($('input[type="search"]'), 'nothing like this');
    await settle(() => expect(keys()).toEqual([]));
    await mounted!.click(button('show-changes'));
    await settle(() => expect(keys()).toEqual([THEME]));
  });

  it('keeps the edits and says what the API said when it refuses them', async () => {
    refusal = Response.json({ detail: 'Not this one' }, { status: 422 });
    await open();
    await mounted!.type(field('fr', THEME), 'Allure');
    await mounted!.click(button('save'));
    await settle(() => expect($('[role="alert"]')?.textContent).toBe('Not this one'));
    expect(field('fr', THEME)?.value).toBe('Allure');
    expect(reload).not.toHaveBeenCalled();
  });

  it('adds a language, which starts from the English, and keeps the edits', async () => {
    await open();
    await mounted!.type(field('fr', THEME), 'Allure');
    await mounted!.click(button('add-language'));
    await mounted!.type($('#language-code'), 'DE');
    expect($<HTMLInputElement>('#language-name')?.value).toBe('Deutsch');
    await mounted!.click(button('add'));
    await settle(() => expect(field('de', THEME)).not.toBeNull());

    expect(writes).toEqual([{ method: 'POST', path: '/api/languages', body: { code: 'de', name: 'Deutsch' } }]);
    expect(field('de', THEME)?.value).toBe('');
    expect(field('de', THEME)?.placeholder).toBe('Theme');
    expect(field('fr', THEME)?.value).toBe('Allure');
    // The Language fields of the other pages have it at once.
    expect(router.refresh).toHaveBeenCalledTimes(1);
    expect(document.cookie).toContain('nexus-language-saved');
    expect($('[data-dialog="add-language"]')).toBeNull();
  });

  it('refuses what is not a code, and a language Nexus has', async () => {
    await open();
    await mounted!.click(button('add-language'));
    await mounted!.type($('#language-code'), 'german!');
    await mounted!.type($('#language-name'), 'Deutsch');
    await mounted!.click(button('add'));
    expect($('[data-dialog="add-language"]')?.textContent).toContain('This is not a language code.');
    expect(writes).toEqual([]);

    refusal = new Response('{}', { status: 409 });
    await mounted!.type($('#language-code'), 'fr');
    await mounted!.click(button('add'));
    await settle(() => expect($('[data-dialog="add-language"]')?.textContent).toContain('Nexus already has this language.'));
  });

  it('speaks French', async () => {
    await open(THEME, 'fr');
    expect(document.body.textContent).toContain('Ajouter une langue');
    expect($('tr[data-key]')?.textContent).toContain('Paramètres de la plateforme');
  });
});
