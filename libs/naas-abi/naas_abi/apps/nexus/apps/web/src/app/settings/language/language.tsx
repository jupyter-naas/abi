'use client';

import { Fragment, useCallback, useDeferredValue, useEffect, useMemo, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Plus, Save } from 'lucide-react';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';
import { TablePager, usePagedRows } from '@/components/settings/users-table/table-pager';
import { Select } from '@/components/ui/input';
import { LoadError, Notice } from '@/components/ui/notice';
import { SearchBox } from '@/components/ui/search-box';
import { usePageState } from '@/hooks/use-page-state';
import { markLanguageSaved } from '@/i18n/locale-cookies';
import { failureText, msg, useText, type Text } from '@/i18n/message';
import { reloadInNewLanguage } from '@/i18n/reload';
import { AddLanguageDialog } from './add-language-dialog';
import { readTexts, saveTexts } from './languages-api';
import { TextCell } from './text-cell';
import {
  changeOf,
  editId,
  fallbackText,
  filterQuery,
  filterRows,
  pendingChanges,
  PLATFORM_LANGUAGE_DRAFT,
  readFilters,
  textProblems,
  textRows,
  TEXT_STATUSES,
  type Edits,
  type SectionId,
  type TextFilters,
  type TextSources,
  type TextStatus,
} from './texts-model';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/organizations/[orgId]/settings/general/general.css';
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
  const router = useRouter();
  const params = useSearchParams();

  const [sources, setSources] = useState<TextSources | null>(null);
  const [loadError, setLoadError] = useState<Text | null>(null);
  const [saveError, setSaveError] = useState<Text | null>(null);
  const [saving, setSaving] = useState(false);
  const [adding, setAdding] = useState(false);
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
  const { changes, invalid } = useMemo(() => pendingChanges(rows, codes, edits), [rows, codes, edits]);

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

  const rowsByKey = useMemo(() => new Map(rows.map((row) => [row.key, row])), [rows]);
  const rowsRef = useRef(rowsByKey);
  rowsRef.current = rowsByKey;

  const onEdit = useCallback((id: string, value: string) => setEdits((now) => ({ ...now, [id]: value })), [setEdits]);
  const onUndo = useCallback(
    (id: string) => setEdits(({ [id]: _, ...rest }) => (Object.keys(rest).length > 0 ? rest : NO_EDITS)),
    [setEdits],
  );
  /** An edit that changes nothing (typed back, or cleared where nothing was saved) is no edit. */
  const onLeave = useCallback(
    (id: string) =>
      setEdits((now) => {
        const [code, key] = [id.slice(0, id.indexOf(':')), id.slice(id.indexOf(':') + 1)];
        const row = rowsRef.current.get(key);
        if (!(id in now) || !row || changeOf(row, code, now[id])) return now;
        const { [id]: _, ...rest } = now;
        return Object.keys(rest).length > 0 ? rest : NO_EDITS;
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

  /** The new column, and the language in every Language field: the page's layouts are rendered
   *  again, without a reload, so the texts being edited stay. */
  const onAdded = () => {
    setAdding(false);
    markLanguageSaved();
    router.refresh();
    void load();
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
            <button
              type="button"
              className="org-settings-primary-button"
              data-action="save"
              onClick={() => void save()}
              disabled={!dirty || invalid > 0 || saving}
            >
              <Save size={16} />
              {saving ? tc('saving') : tc('saveChanges')}
            </button>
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
              aria-label={t('section')}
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
                      {name}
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
                        {row.key.split('.').map((part, index) => (
                          <Fragment key={index}>
                            {index > 0 ? (
                              <>
                                .<wbr />
                              </>
                            ) : null}
                            {part}
                          </Fragment>
                        ))}
                      </p>
                      <p className="platform-language-section">{t(`sections.${row.section}`)}</p>
                    </td>
                    {sources.languages.map(({ code, name }) => {
                      const id = editId(code, row.key);
                      const cell = row.cells[code];
                      const value = edits[id] ?? cell.saved ?? cell.original ?? '';
                      const changed = id in edits && changeOf(row, code, edits[id]) !== null;
                      return (
                        <TextCell
                          key={code}
                          id={id}
                          language={code}
                          label={t('cell', { language: name, key: row.key })}
                          value={value}
                          fallback={fallbackText(row, code)}
                          changed={changed}
                          // A saved text an upgrade left behind says why it does not show, too.
                          problems={changed || cell.saved !== null ? textProblems(row, code, value) : NO_PROBLEMS}
                          disabled={saving}
                          onEdit={onEdit}
                          onLeave={onLeave}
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

      {adding ? <AddLanguageDialog onClose={() => setAdding(false)} onAdded={onAdded} /> : null}
    </div>
  );
}

const NO_PROBLEMS: ReturnType<typeof textProblems> = [];
