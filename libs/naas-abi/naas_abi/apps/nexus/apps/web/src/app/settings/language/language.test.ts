// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createElement } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { clearCookies } from '@/i18n/testing';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
const router = vi.hoisted(() => ({ refresh: vi.fn() }));
vi.mock('next/navigation', () => ({
  useRouter: () => router,
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

// The kit's menu has its own tests, and Radix closes it at once here (jsdom, a second React root on
// the same body): its rows as plain buttons.
vi.mock('@/components/ui/menu', () => ({
  Menu: ({ testId, items }: { testId: string; items: { id: string; label: string; onSelect: () => void }[] }) =>
    createElement(
      'span',
      { 'data-testid': testId },
      items.map((item) => createElement('button', { key: item.id, 'data-item': item.id, onClick: item.onSelect })),
    ),
}));

import { clearPageState } from '@/lib/page-state';
import { clearViewFlag } from '@/lib/view-flag';
import { navigation } from '@/lib/view-model';
import { useAuthStore, type User } from '@/stores/auth';
import PlatformLanguagePage from './language';

const root: User = { id: 'root', email: 'root@example.invalid', name: 'Root', createdAt: new Date() };
const THEME = 'settings.platform.nav.items.theme';
const COUNT = 'settings.platform.language.count';

let languages: { code: string; name: string; revision: string | null }[];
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
    { code: 'en', name: 'English', revision: null },
    { code: 'fr', name: 'Français', revision: '1-a' },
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
      if (init.method && init.method !== 'GET') {
        const body = init.body ? (JSON.parse(String(init.body)) as { code: string; name: string }) : { code: '', name: '' };
        writes.push({ method: init.method, path, body });
        if (refusal) return refusal;
        if (init.method === 'POST') languages = [...languages, { ...body, revision: null }];
        const target = path.split('/')[3];
        if (init.method === 'PATCH') languages = languages.map((l) => (l.code === target ? { ...l, name: body.name } : l));
        if (init.method === 'DELETE') languages = languages.filter((l) => l.code !== target);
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

// The page reads every catalog: on a slow machine that takes a while.
vi.setConfig({ testTimeout: 20_000 });

/** Let the page's reads and renders land until `done` passes. */
async function settle(done: () => void) {
  const deadline = Date.now() + 10_000;
  for (;;) {
    await mounted!.flush();
    try {
      return done();
    } catch (error) {
      if (Date.now() > deadline) throw error;
    }
  }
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
    expect($('[data-field="rows-shown"]')?.textContent).toMatch(/of \d{1,3},\d{3}/);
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

  it('shows the unsaved texts alone, whatever the search and the filters, then all of them again', async () => {
    await open();
    await mounted!.type(field('fr', THEME), 'Allure');
    await mounted!.type($('input[type="search"]'), 'nothing like this');
    await settle(() => expect(keys()).toEqual([]));
    await mounted!.click(button('show-changes'));
    await settle(() => expect(keys()).toEqual([THEME]));
    await mounted!.click(button('show-changes'));
    await settle(() => expect(keys()).toHaveLength(20));
  });

  describe('each column', () => {
    const values = (column: string) =>
      [...document.querySelectorAll(`[data-testid="column-filter-values-${column}"] label`)].map((label) => label.textContent);
    const openFilter = async (column: string) => {
      await mounted!.click($(`[data-filter-trigger="${column}"]`));
      await vi.waitFor(async () => {
        await mounted!.flush();
        expect(values(column).length).toBeGreaterThan(0);
      });
    };
    const tick = (column: string, value: string) =>
      mounted!.click(
        [...document.querySelectorAll(`[data-testid="column-filter-values-${column}"] label`)]
          .find((label) => label.textContent?.startsWith(value))
          ?.querySelector('input') ?? null,
      );

    it('of a language is filtered by where its texts stand, and the address keeps it', async () => {
      await open('');
      await openFilter('fr');
      expect(values('fr')).toEqual(['Edited1', expect.stringMatching(/^Original\d+$/)]);
      await tick('fr', 'Edited');
      await settle(() => expect(keys()).toEqual([THEME]));
      expect(new URLSearchParams(window.location.search).get('filters')).toContain('Edited');
      await mounted!.click(button('clear-filters'));
      await settle(() => expect(keys()).toHaveLength(20));
      expect(window.location.search).toBe('');
    });

    it('an added language has its untranslated texts', async () => {
      languages.push({ code: 'it', name: 'Italiano', revision: '1-a' });
      texts.it = { [THEME]: 'Design' };
      await open('platform.nav.items.t');
      await openFilter('it');
      await tick('it', 'Not translated');
      await settle(() => expect(keys()).not.toContain(THEME));
      expect(keys().length).toBeGreaterThan(0);
    });

    it('of the texts is filtered by section', async () => {
      await open('');
      await openFilter('text');
      expect(values('text')).toContainEqual(expect.stringMatching(/^Platform settings/));
      await tick('text', 'Sign-in');
      await settle(() => expect(keys().every((key) => key?.startsWith('auth.'))).toBe(true));
    });

    it('sorts, and the catalog’s order comes first', async () => {
      await open('');
      expect(keys()[0]).toBe('common.loading');
      await mounted!.click($('[data-sort="fr"]'));
      await settle(() => expect(keys()[0]).not.toBe('common.loading'));
    });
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
    await mounted!.type($('#language-code'), 'IT');
    expect($<HTMLInputElement>('#language-name')?.value).toBe('Italiano');
    await mounted!.click(button('add'));
    await settle(() => expect(field('it', THEME)).not.toBeNull());

    expect(writes).toEqual([{ method: 'POST', path: '/api/languages', body: { code: 'it', name: 'Italiano' } }]);
    expect(field('it', THEME)?.value).toBe('');
    expect(field('it', THEME)?.placeholder).toBe('Theme');
    expect(field('fr', THEME)?.value).toBe('Allure');
    // The Language fields of the other pages have it at once.
    expect(router.refresh).toHaveBeenCalledTimes(1);
    expect(document.cookie).toContain('nexus-language-saved');
    expect($('[data-dialog="add-language"]')).toBeNull();
  });

  describe('an added language', () => {
    const german = () => $('[data-sort="it"]')?.closest('th');
    const menu = (item: string) => mounted!.click($(`[data-testid="language-menu-it"] [data-item="${item}"]`));
    const dialogButton = (label: string) =>
      [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find((b) => b.textContent === label) ?? null;

    beforeEach(() => {
      languages.push({ code: 'it', name: 'Italianno', revision: '1-a' });
      texts.it = { [THEME]: 'Design' };
    });

    it('is the only kind with a menu: the others are part of Nexus', async () => {
      await open();
      expect(document.querySelectorAll('[data-testid^="language-menu-"]')).toHaveLength(1);
    });

    it('is renamed, the edits kept', async () => {
      await open();
      await mounted!.type(field('fr', THEME), 'Allure');
      await menu('rename');
      await mounted!.type($('[role="dialog"] input'), 'Italiano');
      await mounted!.click(dialogButton('Rename'));
      await settle(() => expect(german()?.textContent).toContain('Italiano'));
      expect(writes[0]).toEqual({ method: 'PATCH', path: '/api/languages/it', body: { name: 'Italiano' } });
      expect(field('fr', THEME)?.value).toBe('Allure');
      expect(router.refresh).toHaveBeenCalledTimes(1);
    });

    it('is deleted with its translations once its name is typed', async () => {
      await open();
      await menu('delete');
      expect($('[role="dialog"]')?.textContent).toContain('Its translation is deleted.');
      expect(dialogButton('Delete')?.disabled).toBe(true);
      await mounted!.type($('[role="dialog"] input'), 'Italianno');
      await mounted!.click(dialogButton('Delete'));
      await settle(() => expect(german()).toBeUndefined());
      expect(writes.map(({ method, path }) => [method, path])).toEqual([['DELETE', '/api/languages/it']]);
      expect(reload).not.toHaveBeenCalled();
    });
  });

  it('refuses what is not a code, and a language Nexus has', async () => {
    await open();
    await mounted!.click(button('add-language'));
    await mounted!.type($('#language-code'), 'german!');
    await mounted!.type($('#language-name'), 'Italiano');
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
