import { describe, expect, it } from 'vitest';
import en from '../../../../messages/en.json';
import fr from '../../../../messages/fr.json';
import { flattenMessages } from '@/i18n/overlay';
import { isLanguageCode } from '@/i18n/config';
import { testTranslator } from '@/i18n/testing';
import {
  canonicalCode,
  changeOf,
  editId,
  fallbackText,
  filterQuery,
  filterRows,
  isMissing,
  ownName,
  pendingChanges,
  readFilters,
  sectionOf,
  textProblems,
  textRows,
  type TextFilters,
} from './texts-model';

const languages = [
  { code: 'en', name: 'English' },
  { code: 'fr', name: 'Français' },
  { code: 'de', name: 'Deutsch' },
];
const catalogs = {
  en: new Map([
    ['common.save', 'Save'],
    ['chat.count', '{count, plural, one {# message} other {# messages}}'],
    ['settings.platform.nav.items.theme', 'Theme'],
    ['settings.workspace.empty', ''],
  ]),
  fr: new Map([
    ['common.save', 'Enregistrer'],
    ['chat.count', '{count, plural, one {# message} other {# messages}}'],
    ['settings.platform.nav.items.theme', 'Thème'],
    ['settings.workspace.empty', ''],
  ]),
};
const rows = textRows({ languages, catalogs, saved: { fr: { 'common.save': 'Garder' }, en: { 'common.save': 'Keep' } } });
const [save, count, theme, empty] = rows;
const codes = languages.map(({ code }) => code);
const all: TextFilters = { search: '', section: '', status: 'all' };
const keys = (filters: Partial<TextFilters>, edits = {}) =>
  filterRows(rows, codes, { ...all, ...filters }, edits).map((row) => row.key);

describe('the texts of Nexus, one row each (#2193)', () => {
  it('has every key of en.json, under a section the page names in both languages', () => {
    const real = textRows({ languages, catalogs: { en: flattenMessages(en), fr: flattenMessages(fr) }, saved: {} });
    expect(real.length).toBe(flattenMessages(en).size);
    for (const locale of ['en', 'fr'] as const) {
      const t = testTranslator(locale);
      const unnamed = new Set(
        real.map((row) => row.section).filter((id) => !t.has(`settings.platform.language.sections.${id}`)),
      );
      expect([...unnamed]).toEqual([]);
    }
  });

  it('places a text in its namespace, a settings one in its level', () => {
    expect(sectionOf('chat.count')).toBe('chat');
    expect(sectionOf('settings.platform.nav.items.theme')).toBe('settings.platform');
  });

  it('shows the saved text, else the catalog’s, else the English as it is edited', () => {
    expect(save.cells.fr).toEqual({ original: 'Enregistrer', saved: 'Garder' });
    expect(save.cells.de).toEqual({ original: null, saved: null });
    expect(fallbackText(save, 'fr')).toBe('Enregistrer');
    expect(fallbackText(save, 'de')).toBe('Keep');
    expect(fallbackText(theme, 'de')).toBe('Theme');
  });
});

describe('an edit', () => {
  it('is saved over the catalog’s text', () => {
    expect(changeOf(theme, 'fr', ' Style ')).toEqual({ language: 'fr', key: theme.key, text: 'Style' });
    expect(changeOf(theme, 'de', 'Design')).toEqual({ language: 'de', key: theme.key, text: 'Design' });
  });

  it('cleared, or typed back to the catalog’s, forgets what was saved', () => {
    const back = { language: 'fr', key: save.key, text: null };
    expect(changeOf(save, 'fr', '')).toEqual(back);
    expect(changeOf(save, 'fr', 'Enregistrer')).toEqual(back);
  });

  it('that changes nothing is no change', () => {
    expect(changeOf(save, 'fr', 'Garder')).toBeNull();
    expect(changeOf(theme, 'fr', 'Thème')).toBeNull();
    expect(changeOf(theme, 'fr', '')).toBeNull();
    expect(changeOf(theme, 'de', ' ')).toBeNull();
  });

  it('must keep the variables and forms of the English', () => {
    expect(textProblems(count, 'fr', 'Messages')).toEqual([{ code: 'variable-missing', name: 'count' }]);
    expect(textProblems(count, 'de', '{count, plural, one {# Nachricht} other {# Nachrichten}}')).toEqual([]);
    expect(textProblems(count, 'de', '')).toEqual([]);
  });

  it('counts among the changes, and among those to fix when it does not', () => {
    const edits = {
      [editId('fr', theme.key)]: 'Style',
      [editId('de', count.key)]: 'Nachrichten',
      [editId('de', theme.key)]: '',
      'de:gone.key': 'x',
    };
    const pending = pendingChanges(new Map(rows.map((row) => [row.key, row])), edits);
    expect(pending.changes.map((change) => editId(change.language, change.key))).toEqual([
      editId('fr', theme.key),
      editId('de', count.key),
    ]);
    expect(pending.invalid).toBe(1);
  });
});

describe('the filters', () => {
  it('search the key and the texts of every language', () => {
    expect(keys({ search: 'nav.items' })).toEqual([theme.key]);
    expect(keys({ search: 'thème' })).toEqual([theme.key]);
    expect(keys({ search: 'garder' })).toEqual([save.key]);
  });

  it('keep a section, what is not translated, what was edited, and what is not saved', () => {
    expect(keys({ section: 'settings.platform' })).toEqual([theme.key]);
    expect(keys({ status: 'missing' })).toEqual([save.key, count.key, theme.key]);
    expect(isMissing(empty, 'de')).toBe(false);
    expect(keys({ status: 'edited' })).toEqual([save.key]);
    expect(keys({ status: 'changed' }, { [editId('fr', theme.key)]: 'Style' })).toEqual([theme.key]);
  });

  it('are in the address, so the reload after a save finds them; the unsaved ones are gone by then', () => {
    const filters: TextFilters = { search: 'a b', section: 'settings.platform', status: 'missing' };
    expect(readFilters(new URLSearchParams(filterQuery(filters)))).toEqual(filters);
    expect(filterQuery(all)).toBe('');
    expect(filterQuery({ ...all, status: 'changed' })).toBe('');
    expect(readFilters(new URLSearchParams('show=nonsense'))).toEqual(all);
  });
});

describe('a new language', () => {
  it('has its code written the usual way, and its own name proposed', () => {
    expect(canonicalCode(' DE ')).toBe('de');
    expect(canonicalCode('pt_br')).toBe('pt-BR');
    expect(canonicalCode('not a code')).toBeNull();
    expect(canonicalCode('')).toBeNull();
    expect(isLanguageCode(canonicalCode('zh-hant'))).toBe(true);
    expect(ownName('de')).toBe('Deutsch');
    expect(ownName('es')).toBe('Español');
    expect(ownName('zz')).toBe('');
  });
});
