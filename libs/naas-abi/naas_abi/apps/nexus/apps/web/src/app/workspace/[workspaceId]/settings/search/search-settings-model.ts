/**
 * Settings › Search, laid out as Settings › Users: one row per search topic, Nexus feature and web
 * engine, the table's columns (search, sort, filter, export). Pure: the view is `page.tsx`.
 */
import type { SettingsColumn } from '@/components/settings/users-table/settings-table';
import { msg, type Message, type Text } from '@/i18n/message';
import type { SearchTopic } from '@/lib/search-topics';
import {
  FEATURE_SCOPES, WEB_ENGINES, scopeGroupLabel, webEngineScopeId, type ScopeKind, type SearchScope,
} from '@/lib/search-scopes';

/** Shows a `Text` in the page's language (`useText()`). */
export type ShowText = (text: Text) => string;

/** A row's group: the kinds of scope of the search (topics, Nexus features, web engines). */
export type SearchGroup = ScopeKind;
/** Topics first, then the Nexus features, then the web engines. */
const GROUP_ORDER: SearchGroup[] = ['topic', 'feature', 'web'];

/** A row's type: where a topic comes from (or a topic not saved yet), a Nexus feature, a web engine. */
export type SearchEntryType = SearchTopic['source'] | 'draft' | 'feature' | 'engine';

/** The name of a row's type (Built-in, Customized, Custom, Draft, Nexus feature, Web engine). */
export const entryTypeLabel = (type: SearchEntryType): Message => msg(`settings.workspace.search.types.${type}`);

type WebEngine = (typeof WEB_ENGINES)[number];
type EntryBase = {
  /** The row's id: the topic id, the scope id, or `web.<engine>`. */
  id: string;
  name: Text;
  group: SearchGroup;
  type: SearchEntryType;
  on: boolean;
};

/** A row of the table: a topic, a Nexus feature or a web engine. */
export type SearchEntry =
  | (EntryBase & { kind: 'topic'; topic: SearchTopic })
  | (EntryBase & { kind: 'feature'; scope: SearchScope; available: boolean })
  | (EntryBase & { kind: 'engine'; engine: WebEngine });

/** Every row, topics first: a feature off in the workspace is listed, never on. */
export function searchEntries({
  topics,
  drafts,
  disabledScopes,
  featureOn,
}: {
  topics: readonly SearchTopic[];
  /** Topics created here and not saved yet. */
  drafts: ReadonlySet<string>;
  disabledScopes: readonly string[];
  featureOn: (scope: SearchScope) => boolean;
}): SearchEntry[] {
  return [
    ...topics.map(
      (topic): SearchEntry => ({
        kind: 'topic',
        topic,
        id: topic.id,
        name: topic.plural_label,
        group: 'topic',
        type: drafts.has(topic.id) ? 'draft' : topic.source,
        on: topic.enabled,
      }),
    ),
    ...FEATURE_SCOPES.map((scope): SearchEntry => {
      const available = featureOn(scope);
      return {
        kind: 'feature',
        scope,
        available,
        id: scope.id,
        name: scope.label,
        group: 'feature',
        type: 'feature',
        on: available && !disabledScopes.includes(scope.id),
      };
    }),
    ...WEB_ENGINES.map((engine): SearchEntry => {
      const id = webEngineScopeId(engine.id);
      return {
        kind: 'engine',
        engine,
        id,
        name: engine.label,
        group: 'web',
        type: 'engine',
        on: !disabledScopes.includes(id),
      };
    }),
  ];
}

/** What a feature or engine row says under its name ('' for a topic). */
export function entryDescription(entry: SearchEntry, text: ShowText): string {
  if (entry.kind === 'topic') return '';
  if (entry.kind === 'engine') {
    return text(msg('settings.workspace.search.leavesNexus', { description: text(entry.engine.description) }));
  }
  const description = text(entry.scope.description);
  return entry.available
    ? description
    : text(msg('settings.workspace.search.featureOff', { description, feature: text(entry.scope.label) }));
}

export type SearchColumnId = 'name' | 'group' | 'type' | 'enabled';
export function searchColumns(text: ShowText): SettingsColumn<SearchColumnId>[] {
  return [
    { id: 'name', label: text(msg('common.name')) },
    { id: 'group', label: text(msg('settings.workspace.search.columns.group')) },
    { id: 'type', label: text(msg('common.type')) },
    { id: 'enabled', label: text(msg('common.enabled')), className: 'w-28' },
  ];
}

const enabledLabel = (on: boolean) => msg(on ? 'common.enabled' : 'common.disabled');

/** What a column filter sees of a row. */
export function searchCellValues(entry: SearchEntry, column: SearchColumnId, text: ShowText): string[] {
  if (column === 'name') return [text(entry.name)];
  if (column === 'group') return [text(scopeGroupLabel(entry.group))];
  if (column === 'type') return [text(entryTypeLabel(entry.type))];
  return [text(enabledLabel(entry.on))];
}

/** What a column sorts on: groups in their own order (topics, features, engines). */
export function searchSortValue(entry: SearchEntry, column: SearchColumnId, text: ShowText): string | number {
  if (column === 'group') return GROUP_ORDER.indexOf(entry.group);
  return searchCellValues(entry, column, text).join(', ');
}

/** What the search bar reads of a row. */
export function searchSearchTexts(entry: SearchEntry, text: ShowText): string[] {
  return [
    text(entry.name),
    entry.id,
    entryDescription(entry, text),
    text(scopeGroupLabel(entry.group)),
    text(entryTypeLabel(entry.type)),
  ];
}

export function searchExportHeaders(text: ShowText): string[] {
  return [
    msg('common.name'),
    msg('settings.workspace.search.columns.id'),
    msg('settings.workspace.search.columns.group'),
    msg('common.type'),
    msg('common.enabled'),
  ].map(text);
}

export function searchExportRow(entry: SearchEntry, text: ShowText): string[] {
  return [
    text(entry.name),
    entry.id,
    text(scopeGroupLabel(entry.group)),
    text(entryTypeLabel(entry.type)),
    text(msg(entry.on ? 'common.yes' : 'common.no')),
  ];
}

/** Whether a row's switch may change: the caller edits search, a feature is on in the workspace,
 *  a topic is saved (a draft is not). */
export function entrySwitchable(entry: SearchEntry, { canEdit, drafts }: { canEdit: boolean; drafts: ReadonlySet<string> }): boolean {
  if (!canEdit) return false;
  if (entry.kind === 'feature') return entry.available;
  if (entry.kind === 'topic') return !drafts.has(entry.id);
  return true;
}
