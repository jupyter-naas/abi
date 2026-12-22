import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import en from '../../messages/en.json';
import fr from '../../messages/fr.json';
import { loadMessages, resetMergedCatalogs } from './messages';
import { platformLanguages, resetPlatformLanguages, type PlatformLanguage } from './platform-languages';

/** The API: the languages, and the texts edited in each. */
let languages: PlatformLanguage[];
let texts: Record<string, Record<string, string>>;
let down = false;
const calls: string[] = [];

const THEME = 'settings.platform.nav.items.theme';
const theme = (catalog: typeof en) => catalog.settings.platform.nav.items.theme;
const load = async (code: string, stamp: string | null = null) => loadMessages(code, await platformLanguages(stamp));
const language = (code: string, name: string, added: boolean, revision: string | null): PlatformLanguage => ({
  code,
  name,
  added,
  revision,
});

beforeEach(() => {
  down = false;
  calls.length = 0;
  languages = [language('en', 'English', false, null), language('fr', 'Français', false, null)];
  texts = {};
  resetPlatformLanguages();
  resetMergedCatalogs();
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string) => {
      const { pathname, search } = new URL(input);
      calls.push(pathname + search);
      if (down) return new Response('no', { status: 503 });
      const code = /^\/api\/languages\/([^/]+)\/texts$/.exec(pathname)?.[1];
      return Response.json(code ? { texts: texts[code] ?? {} } : { languages });
    }),
  );
});

afterEach(() => vi.unstubAllGlobals());

describe('the catalog of a page, with what an administrator changed (#2193)', () => {
  it('is the file’s, and asks for no text, while nothing is edited', async () => {
    expect(await load('fr')).toEqual(fr);
    expect(calls).toEqual(['/api/languages']);
  });

  it('shows an edited text over the file’s, and leaves the file as it is', async () => {
    languages[1].revision = '1-a';
    texts.fr = { [THEME]: 'Style' };
    const catalog = await load('fr');
    expect(theme(catalog)).toBe('Style');
    expect(catalog.settings.platform.nav.items.general).toBe(fr.settings.platform.nav.items.general);
    expect(catalog.common).toBe((await load('fr')).common);
    expect(theme(fr as typeof en)).toBe('Thème');
    expect(theme(await load('en'))).toBe('Theme');
  });

  it('reads the texts once per revision, and again after a save', async () => {
    languages[1].revision = '1-a';
    texts.fr = { [THEME]: 'Style' };
    await load('fr');
    await load('fr');
    expect(calls.filter((url) => url.includes('/texts'))).toEqual(['/api/languages/fr/texts?v=1-a']);

    languages = [languages[0], { ...languages[1], revision: '1-b' }];
    texts.fr = { [THEME]: 'Allure' };
    expect(theme(await load('fr', '1766400000000'))).toBe('Allure');
    expect(calls.at(-2)).toBe('/api/languages?v=1766400000000');
    expect(calls.at(-1)).toBe('/api/languages/fr/texts?v=1-b');
  });

  it('starts an added language from the English texts, those edited included', async () => {
    languages.push(language('de', 'Deutsch', true, null));
    expect(await load('de')).toEqual(en);

    languages[0].revision = '1-a';
    texts.en = { [THEME]: 'Look' };
    expect(theme(await load('de'))).toBe('Look');

    languages[2].revision = '1-a';
    texts.de = { 'settings.platform.nav.items.general': 'Allgemein' };
    const german = await load('de');
    expect(german.settings.platform.nav.items.general).toBe('Allgemein');
    expect(theme(german)).toBe('Look');

    // An English text saved since shows in the added language too.
    languages[0] = { ...languages[0], revision: '1-b' };
    texts.en = { [THEME]: 'Style' };
    expect(theme(await load('de'))).toBe('Style');
  });

  it('leaves out a text whose message an upgrade dropped or changed', async () => {
    languages[1].revision = '3-a';
    texts.fr = {
      'gone.since': 'Parti',
      'settings.platform.nav.items': 'Un groupe',
      'settings.platform.theme.sections': 'Sans variable',
      [THEME]: 'Style',
    };
    const catalog = await load('fr');
    expect(theme(catalog)).toBe('Style');
    expect(catalog.settings.platform.theme.sections).toBe(fr.settings.platform.theme.sections);
    expect('gone' in catalog).toBe(false);
  });

  it('does not reach outside the catalog, whatever a key says', async () => {
    languages[1].revision = '1-a';
    texts.fr = { '__proto__.polluted': 'x', 'constructor.name': 'x' };
    await load('fr');
    expect(({} as Record<string, unknown>).polluted).toBeUndefined();
  });

  it('shows the file’s texts when the API fails, and keeps the languages it last gave', async () => {
    languages.push(language('de', 'Deutsch', true, null));
    await platformLanguages(null);
    down = true;
    expect((await platformLanguages(null)).map(({ code }) => code)).toEqual(['en', 'fr', 'de']);
    const edited = [{ ...languages[1], revision: 'never-read' }, { ...languages[2], revision: 'never-read' }];
    expect(await loadMessages('fr', edited)).toEqual(fr);
    expect(await loadMessages('de', edited)).toEqual(en);
  });

  it('keeps the catalogs of this build and drops what is not a language', async () => {
    languages = [language('de', 'Deutsch', true, null), language('../x', 'Bad', true, null)];
    expect((await platformLanguages(null)).map(({ code }) => code)).toEqual(['en', 'fr', 'de']);
  });
});
