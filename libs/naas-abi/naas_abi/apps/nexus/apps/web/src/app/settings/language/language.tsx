'use client';

import { useCallback, useDeferredValue, useEffect, useMemo, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useLocale, useTranslations } from 'next-intl';
import { MoreHorizontal, Plus } from 'lucide-react';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';
import { BreakableUrl } from '@/components/chat/url-wrap';
import { FormSaveButton } from '@/components/settings/instance-form';
import { TablePager, usePagedRows } from '@/components/settings/users-table/table-pager';
import { useConfirm, usePrompt } from '@/components/ui/dialogs';
import { Select } from '@/components/ui/input';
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
  filterQuery,
  filterRows,
  pendingChanges,
  PLATFORM_LANGUAGE_DRAFT,
  readFilters,
  textRows,
  TEXT_STATUSES,
  type Edits,
  type SectionId,
  type TextFilters,
  type TextSources,
  type TextStatus,
} from './texts-model';
import '@/app/organizations/[orgId]/settings/users/users.css';
import './language.css';

const NO_EDITS: Edits = {};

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
  const [filters, setFilters] = useState<TextFilters>(() => readFilters(params));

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
  const codes = useMemo(() => (sources ? sources.languages.map(({ code }) => code) : []), [sources]);
  const sections = useMemo(() => [...new Set(rows.map((row) => row.section))], [rows]);
  const rowsByKey = useMemo(() => new Map(rows.map((row) => [row.key, row])), [rows]);
  const { changes, invalid } = useMemo(() => pendingChanges(rowsByKey, edits), [rowsByKey, edits]);

  // Typing in the search or in a cell stays ahead of the filter over every row.
  const wanted = useDeferredValue(filters);
  const waiting = useDeferredValue(wanted.status === 'changed' ? edits : NO_EDITS);
  const shown = useMemo(() => filterRows(rows, codes, wanted, waiting), [rows, codes, wanted, waiting]);
  const paged = usePagedRows(shown, filterQuery(wanted) + wanted.status);

  const narrow = (next: Partial<TextFilters>) => {
    const all = { ...filters, ...next };
    setFilters(all);
    const query = filterQuery(all);
    window.history.replaceState(null, '', query ? `?${query}` : window.location.pathname);
  };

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
    if (filters.status === 'changed') narrow({ status: 'all' });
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

  const statuses = TEXT_STATUSES.filter((status) => status !== 'changed' || dirty || filters.status === 'changed');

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
          {filters.status !== 'changed' ? (
            <button
              type="button"
              className="org-settings-general-draft-discard"
              data-action="show-changes"
              onClick={() => narrow({ status: 'changed', search: '', section: '' })}
            >
              {t('showChanges')}
            </button>
          ) : null}
          <button type="button" className="org-settings-general-draft-discard" data-action="discard" onClick={discard}>
            {tc('discardChanges')}
          </button>
        </div>
      ) : null}

      {loadError ? <LoadError onRetry={() => void load()}>{text(loadError)}</LoadError> : null}
      {!sources && !loadError ? <div className="org-settings-loading">{tc('loading')}</div> : null}

      {sources ? (
        <>
          <div className="platform-language-filters">
            <SearchBox
              value={filters.search}
              onChange={(search) => narrow({ search })}
              placeholder={t('searchPlaceholder')}
            />
            <Select
              aria-label={tc('section')}
              data-filter="section"
              value={filters.section}
              onChange={(event) => narrow({ section: event.target.value as SectionId | '' })}
            >
              <option value="">{t('allSections')}</option>
              {sections.map((section) => (
                <option key={section} value={section}>
                  {t(`sections.${section}`)}
                </option>
              ))}
            </Select>
            <Select
              aria-label={t('status.label')}
              data-filter="status"
              value={filters.status}
              onChange={(event) => narrow({ status: event.target.value as TextStatus })}
            >
              {statuses.map((status) => (
                <option key={status} value={status}>
                  {t(`status.${status}`)}
                </option>
              ))}
            </Select>
          </div>

          <div className="org-settings-users-table-wrap">
            <table
              className="org-settings-users-table platform-language-table"
              style={{ minWidth: 260 + 260 * codes.length }}
            >
              <thead>
                <tr>
                  <th scope="col">{t('text')}</th>
                  {sources.languages.map(({ code, name }) => (
                    <th key={code} scope="col" lang={code} data-language={code}>
                      <span className="platform-language-name">
                        {name}
                        {/* A language with a catalog is part of Nexus: only an added one is managed here. */}
                        {isLocale(code) ? null : (
                          <Menu
                            align="end"
                            testId={`language-menu-${code}`}
                            trigger={
                              <button
                                type="button"
                                className="platform-language-menu"
                                aria-label={t('manage', { name })}
                                disabled={saving}
                              >
                                <MoreHorizontal size={14} />
                              </button>
                            }
                            items={[
                              { id: 'rename', label: tc('rename'), onSelect: () => void rename({ code, name }) },
                              {
                                id: 'delete',
                                label: tc('delete'),
                                destructive: true,
                                onSelect: () => void remove({ code, name }),
                              },
                            ]}
                          />
                        )}
                      </span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {shown.length === 0 ? (
                  <tr>
                    <td colSpan={codes.length + 1} className="org-settings-users-no-match">
                      {t('noMatch')}
                    </td>
                  </tr>
                ) : null}
                {paged.pageRows.map((row) => (
                  <tr key={row.key} data-key={row.key}>
                    <td>
                      <p className="platform-language-key">
                        <BreakableUrl text={row.key} />
                      </p>
                      <p className="platform-language-section">{t(`sections.${row.section}`)}</p>
                    </td>
                    {sources.languages.map(({ code, name }) => {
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
          <TablePager total={shown.length} paged={paged} />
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
