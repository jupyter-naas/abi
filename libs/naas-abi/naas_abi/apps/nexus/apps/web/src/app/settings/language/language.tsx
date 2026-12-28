'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useLocale, useTranslations } from 'next-intl';
import { MoreHorizontal, Plus } from 'lucide-react';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';
import { BreakableUrl } from '@/components/chat/url-wrap';
import { FormSaveButton } from '@/components/settings/instance-form';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
  type SettingsColumn,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { useConfirm, usePrompt } from '@/components/ui/dialogs';
import { Menu } from '@/components/ui/menu';
import { LoadError, Notice } from '@/components/ui/notice';
import { SearchBox } from '@/components/ui/search-box';
import { usePageState } from '@/hooks/use-page-state';
import { isLocale, type Language } from '@/i18n/config';
import { markLanguageSaved } from '@/i18n/locale-cookies';
import { failureText, msg, useText, type Text } from '@/i18n/message';
import { reloadInNewLanguage } from '@/i18n/reload';
import { AddLanguageDialog } from './add-language-dialog';
import { readTexts, removeLanguage, renameLanguage, saveTexts } from './languages-api';
import { TextCell } from './text-cell';
import {
  changeOf,
  editId,
  ownText,
  pendingChanges,
  PLATFORM_LANGUAGE_DRAFT,
  readTableQuery,
  tableQuery,
  textRows,
  textStatus,
  type Edits,
  type TextRow,
  type TextSources,
} from './texts-model';
import '@/app/organizations/[orgId]/settings/users/users.css';
import './language.css';

const NO_EDITS: Edits = {};
/** The first column's id; the others are their language's code. */
const TEXT_COLUMN = 'text';

/**
 * Platform Settings › Language (#2193): every text of Nexus, one row each, in every language it
 * has. A platform admin (`nexus:UpdatePlatformLanguages`) edits them in place, over the catalogs
 * that ship with the code, and adds languages. Edits wait for the page's Save, as on General;
 * saving reloads the page in the new texts.
 */
export default function PlatformLanguagePage() {
  const t = useTranslations('settings.platform.language');
  const tc = useTranslations('common');
  const text = useText();
  const locale = useLocale();
  const router = useRouter();
  const params = useSearchParams();

  const [sources, setSources] = useState<TextSources | null>(null);
  const [loadError, setLoadError] = useState<Text | null>(null);
  const [saveError, setSaveError] = useState<Text | null>(null);
  const [saving, setSaving] = useState(false);
  const [adding, setAdding] = useState(false);
  const { prompt, dialog: promptDialog } = usePrompt();
  const { confirm, dialog: confirmDialog } = useConfirm();
  const [edits, setEdits] = usePageState<Edits>(PLATFORM_LANGUAGE_DRAFT, NO_EDITS);
  const [onlyChanged, setOnlyChanged] = useState(false);
  const [initial] = useState(() => readTableQuery(params));

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setSources(await readTexts());
    } catch (reason) {
      setLoadError(failureText(reason, msg('settings.platform.language.loadFailed')));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const rows = useMemo(() => (sources ? textRows(sources) : []), [sources]);
  const rowsByKey = useMemo(() => new Map(rows.map((row) => [row.key, row])), [rows]);
  const { changes, invalid } = useMemo(() => pendingChanges(rowsByKey, edits), [rowsByKey, edits]);

  const onEdit = useCallback((id: string, value: string) => setEdits((now) => ({ ...now, [id]: value })), [setEdits]);
  const onUndo = useCallback(
    (id: string) =>
      setEdits((now) => {
        if (!(id in now)) return now;
        const { [id]: _, ...rest } = now;
        return rest;
      }),
    [setEdits],
  );

  const dirty = changes.length > 0;
  // The unsaved texts alone, whatever the filters, while there are some.
  const changedOnly = onlyChanged && dirty;
  const listed = useMemo(() => {
    if (!changedOnly) return rows;
    const keys = new Set(changes.map((change) => change.key));
    return rows.filter((row) => keys.has(row.key));
  }, [rows, changes, changedOnly]);

  const save = async () => {
    if (!dirty || invalid > 0 || saving) return;
    setSaving(true);
    setSaveError(null);
    try {
      await saveTexts(changes);
      setEdits(NO_EDITS);
      reloadInNewLanguage({ scopeChanged: true });
    } catch (reason) {
      setSaveError(failureText(reason, msg('settings.platform.language.saveFailed')));
      setSaving(false);
    }
  };

  const discard = () => {
    setEdits(NO_EDITS);
    setSaveError(null);
    setOnlyChanged(false);
  };

  /** The columns, and the choices of every Language field: the page's layouts are rendered again,
   *  without a reload, so the texts being edited stay. */
  const onLanguagesChanged = () => {
    markLanguageSaved();
    router.refresh();
    void load();
  };

  const rename = async ({ code, name }: Language) => {
    const next = await prompt({ title: t('renameTitle', { name }), defaultValue: name, confirmLabel: tc('rename') });
    if (!next || next === name) return;
    setSaveError(null);
    try {
      await renameLanguage(code, next);
      onLanguagesChanged();
    } catch (reason) {
      setSaveError(failureText(reason, msg('settings.platform.language.renameFailed')));
    }
  };

  const remove = async ({ code, name }: Language) => {
    const translated = Object.keys(sources?.saved[code] ?? {}).length;
    const sure = await confirm({
      title: t('removeTitle', { name }),
      description: t('removeDescription', { count: translated }),
      confirmLabel: tc('delete'),
      // Translations cannot be brought back: the name is typed first.
      confirmText: translated > 0 ? name : undefined,
    });
    if (!sure) return;
    setSaveError(null);
    try {
      await removeLanguage(code);
    } catch (reason) {
      setSaveError(failureText(reason, msg('settings.platform.language.removeFailed')));
      return;
    }
    // The page itself was in it: it is rendered whole in the next language.
    if (locale === code) reloadInNewLanguage({ scopeChanged: true });
    else onLanguagesChanged();
  };

  const order = useMemo(() => new Map(rows.map((row, index) => [row.key, index])), [rows]);
  const languages = sources?.languages ?? [];
  // The names, not their menus: what the rows are filtered and sorted by.
  const columns = useMemo<SettingsColumn<string>[]>(
    () => [
      { id: TEXT_COLUMN, label: t('text') },
      ...(sources?.languages ?? []).map(({ code, name }) => ({ id: code, label: name })),
    ],
    [sources, t],
  );
  const table = useSettingsTable<TextRow, string>({
    rows: listed,
    columns,
    cellValues: (row, column) => [column === TEXT_COLUMN ? row.key : ownText(row, column)],
    // The texts are too many to tick: a section, or where the text of a language stands.
    facetValues: (row, column) => {
      if (column === TEXT_COLUMN) return [t(`sections.${row.section}`)];
      const status = textStatus(row, column);
      return status ? [t(`status.${status}`)] : [];
    },
    searchTexts: (row) => [row.key, ...languages.map(({ code }) => ownText(row, code))],
    // The catalog's order keeps the texts of a page together.
    sortValue: (row, column) => (column === TEXT_COLUMN ? (order.get(row.key) ?? 0) : ownText(row, column)),
    initialSort: TEXT_COLUMN,
    initialSearch: initial.search,
    initialFilters: initial.filters,
  });
  const query = tableQuery(table.search, table.filters);
  useEffect(() => {
    window.history.replaceState(null, '', query ? `?${query}` : window.location.pathname);
  }, [query]);

  const menuOf = (language: Language) =>
    // A language with a catalog is part of Nexus: only an added one is managed here.
    isLocale(language.code) ? null : (
      <Menu
        align="end"
        testId={`language-menu-${language.code}`}
        trigger={
          <button
            type="button"
            className="platform-language-menu"
            aria-label={t('manage', { name: language.name })}
            disabled={saving}
          >
            <MoreHorizontal size={14} />
          </button>
        }
        items={[
          { id: 'rename', label: tc('rename'), onSelect: () => void rename(language) },
          { id: 'delete', label: tc('delete'), destructive: true, onSelect: () => void remove(language) },
        ]}
      />
    );

  return (
    <div className="platform-language-page">
      <OrgSettingsPageHeader
        title={t('title')}
        badge={sources ? t('count', { count: rows.length }) : undefined}
        subtitle={t('subtitle')}
        actions={
          <>
            <button
              type="button"
              className="org-settings-users-secondary-button"
              data-action="add-language"
              onClick={() => setAdding(true)}
              disabled={!sources || saving}
            >
              <Plus size={16} />
              {t('add')}
            </button>
            <FormSaveButton dirty={dirty} saving={saving} disabled={invalid > 0} onSave={() => void save()} />
          </>
        }
      />

      {saveError ? <Notice tone="error">{text(saveError)}</Notice> : null}
      {dirty ? (
        <div className="org-settings-general-draft" role="status">
          <p className="org-settings-general-draft-text">
            {t('unsaved', { count: changes.length })}
            {invalid > 0 ? ` ${t('invalid', { count: invalid })}` : null}
          </p>
          <button
            type="button"
            className="org-settings-general-draft-discard"
            data-action="show-changes"
            aria-pressed={changedOnly}
            onClick={() => {
              table.clear();
              setOnlyChanged(!changedOnly);
            }}
          >
            {changedOnly ? t('showAll') : t('showChanges')}
          </button>
          <button type="button" className="org-settings-general-draft-discard" data-action="discard" onClick={discard}>
            {tc('discardChanges')}
          </button>
        </div>
      ) : null}

      {loadError ? <LoadError onRetry={() => void load()}>{text(loadError)}</LoadError> : null}
      {!sources && !loadError ? <div className="org-settings-loading">{tc('loading')}</div> : null}

      {sources ? (
        <>
          <div className="platform-language-search">
            <SearchBox
              value={table.search}
              onChange={table.setSearch}
              placeholder={t('searchPlaceholder')}
              className="flex-1"
            />
            <SettingsTableClear table={table} />
          </div>

          <div className="org-settings-users-table-wrap">
            <table
              className="org-settings-users-table platform-language-table"
              style={{ minWidth: 260 * columns.length }}
            >
              <SettingsTableHead
                table={{
                  ...table,
                  columns: columns.map((column) => {
                    const language = languages.find(({ code }) => code === column.id);
                    return language ? { ...column, extra: menuOf(language) } : column;
                  }),
                }}
              />
              <tbody>
                {table.shown.length === 0 ? <SettingsTableNoMatch colSpan={columns.length} /> : null}
                {table.paged.pageRows.map((row) => (
                  <tr key={row.key} data-key={row.key}>
                    <td>
                      <p className="platform-language-key">
                        <BreakableUrl text={row.key} />
                      </p>
                      <p className="platform-language-section">{t(`sections.${row.section}`)}</p>
                    </td>
                    {languages.map(({ code, name }) => {
                      const typed = edits[editId(code, row.key)];
                      return (
                        <TextCell
                          key={code}
                          row={row}
                          language={code}
                          label={t('cell', { language: name, key: row.key })}
                          typed={typed}
                          changed={typed !== undefined && changeOf(row, code, typed) !== null}
                          disabled={saving}
                          onEdit={onEdit}
                          onUndo={onUndo}
                        />
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <TablePager total={table.shown.length} paged={table.paged} />
        </>
      ) : null}

      {adding ? (
        <AddLanguageDialog
          onClose={() => setAdding(false)}
          onAdded={() => {
            setAdding(false);
            onLanguagesChanged();
          }}
        />
      ) : null}
      {promptDialog}
      {confirmDialog}
    </div>
  );
}
