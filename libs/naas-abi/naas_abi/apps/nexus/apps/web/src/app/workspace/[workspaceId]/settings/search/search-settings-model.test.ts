import { describe, expect, it } from 'vitest';
import { blankTopic } from '@/lib/search-topics';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';
import { FEATURE_SCOPES, WEB_ENGINES } from '@/lib/search-scopes';
import {
  entryDescription,
  entrySwitchable,
  searchCellValues,
  searchEntries,
  searchExportRow,
  searchSearchTexts,
  searchSortValue,
} from './search-settings-model';

const t = testTranslator('en');
/** A `Text` in English, as `useText()` shows it. */
const text = (value: Text) => (typeof value === 'string' ? value : t(value.key as never, value.values as never));

const people = { ...blankTopic('people'), plural_label: 'People', source: 'builtin' as const };
const projects = { ...blankTopic('project'), plural_label: 'Projects', enabled: false };

function entries({ off = [] as string[], featureOn = true } = {}) {
  return searchEntries({
    topics: [people, projects],
    drafts: new Set(['project']),
    disabledScopes: off,
    featureOn: () => featureOn,
  });
}

describe('the rows of Settings › Search', () => {
  it('lists topics, then the Nexus features, then the web engines', () => {
    const rows = entries();
    expect(rows.map((row) => row.kind)).toEqual([
      'topic',
      'topic',
      ...FEATURE_SCOPES.map(() => 'feature'),
      ...WEB_ENGINES.map(() => 'engine'),
    ]);
    expect(rows.at(-1)?.id).toBe(`web.${WEB_ENGINES.at(-1)!.id}`);
  });

  it('types a topic by where it comes from, Draft while it is not saved', () => {
    const [builtin, draft] = entries();
    expect(searchCellValues(builtin!, 'type', text)).toEqual(['Built-in']);
    expect(searchCellValues(draft!, 'type', text)).toEqual(['Draft']);
    expect(searchCellValues(draft!, 'enabled', text)).toEqual(['Disabled']);
  });

  it('a feature off in the workspace is never on, and says why', () => {
    const scope = FEATURE_SCOPES[0]!;
    const off = entries({ featureOn: false }).find((row) => row.id === scope.id)!;
    expect(searchCellValues(off, 'enabled', text)).toEqual(['Disabled']);
    expect(entryDescription(off, text)).toBe('Conversation titles — the Chats feature is off in this workspace');
    const disabled = entries({ off: [scope.id] }).find((row) => row.id === scope.id)!;
    expect(disabled.on).toBe(false);
    expect(entries().find((row) => row.id === scope.id)!.on).toBe(true);
  });

  it('sorts groups as listed, filters and searches on group and type', () => {
    const rows = entries();
    const [topic] = rows;
    const engine = rows.at(-1)!;
    expect(searchSortValue(topic!, 'group', text)).toBeLessThan(searchSortValue(engine, 'group', text) as number);
    expect(searchCellValues(engine, 'group', text)).toEqual(['Web']);
    expect(searchSearchTexts(engine, text)).toContain('Web engine');
    expect(searchSearchTexts(engine, text).join(' ')).toContain('DuckDuckGo instant answers (free API) — the query leaves Nexus');
  });

  it('exports a row as the table shows it', () => {
    expect(searchExportRow(entries()[0]!, text)).toEqual(['People', 'people', 'Custom', 'Built-in', 'Yes']);
  });

  it('switches a row only for an editor, a feature on here, a topic saved', () => {
    const drafts = new Set(['project']);
    const all = entries({ featureOn: false });
    const byId = (id: string) => all.find((e) => e.id === id)!;
    expect(entrySwitchable(byId('people'), { canEdit: true, drafts })).toBe(true);
    expect(entrySwitchable(byId('project'), { canEdit: true, drafts })).toBe(false);
    expect(entrySwitchable(byId(FEATURE_SCOPES[0].id), { canEdit: true, drafts })).toBe(false);
    expect(entrySwitchable(byId(`web.${WEB_ENGINES[0].id}`), { canEdit: true, drafts })).toBe(true);
    expect(entrySwitchable(byId('people'), { canEdit: false, drafts })).toBe(false);
  });
});
