'use client';

import { StatusLine } from '@/components/ui/status-line';
import Link from 'next/link';
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { AlertCircle } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { translate, UserError, useText } from '@/i18n/message';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import { ownerHref } from '@/components/access/policies/policy-owners';
import { TopicIcon } from '@/components/search/topic-icon';
import { BulkBar, SelectAllCell, SelectRowCell, onOffActions, useRowSelection } from '@/components/settings/bulk-access';
import { SettingsPageHeader, SettingsTableToolbar } from '@/components/settings/settings-ui';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import { Badge } from '@/components/ui/badge';
import { Checkbox } from '@/components/ui/checkbox';
import { Loading } from '@/components/ui/spinner';
import { Notice } from '@/components/ui/notice';
import { isNewOrganizationsTarget } from '@/lib/access-model/target';
import { createOfferApi, type OfferApi, type OfferState } from '@/lib/access-model/workspace-offer';
import {
  sourceBulkChanges,
  sourceCellValues,
  sourceColumns,
  sourceDescription,
  sourceExportHeaders,
  sourceExportRow,
  sourceNote,
  sourceRows,
  sourceSearchTexts,
  sourceSortValue,
  type SourceRow,
} from './search-sources-offer-model';
import { entryTypeLabel } from './search-settings-model';
import { scopeGroupLabel } from '@/lib/search-scopes';

const DEFAULT_API = createOfferApi();

function message(error: unknown, fallback: string): string {
  return error instanceof UserError ? translate(error.text) : error instanceof Error && error.message ? error.message : fallback;
}

/**
 * Features › Search above a workspace (#1913): the search sources the workspaces of an
 * organization may offer ("<O> access", Organization settings, and Platform settings with the
 * organization picked atop) or what a new organization starts offering (Platform settings), laid out as
 * a workspace's Search (its topics are a workspace's own). A table of switches: each change is
 * saved at once, and said; the sources selected change together. One a policy above closes shows
 * closed.
 */
export function SearchSourcesOffer({
  target,
  pickerPrefix,
  api = DEFAULT_API,
}: {
  /** `org:<id>` or `new-organizations` (`lib/access-model/target`). */
  target: string;
  /** Platform settings: the Organization picker (an organization, or New organizations). */
  pickerPrefix?: ReactNode;
  api?: OfferApi;
}) {
  const t = useTranslations('settings.workspace.search.sourcesOffer');
  const ts = useTranslations('settings.workspace.search');
  const text = useText();
  const pages = useWorkspaceSettingsText();
  /** The batch actions: offer the sources selected, or take them back. */
  const bulkActions = useMemo(
    () => onOffActions({ on: t('bulk.offer'), off: t('bulk.takeBack') }, (on) => (on ? t('bulk.offerDetail') : t('bulk.takeBackDetail'))),
    [t],
  );
  const [state, setState] = useState<OfferState | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      setState(await api.read(target));
      setError('');
    } catch (e) {
      setError(message(e, t('errors.read')));
    }
  }, [api, target, t]);

  useEffect(() => {
    setState(null);
    setNotice('');
    void load();
  }, [load]);

  const newOrganizations = isNewOrganizationsTarget(target);
  const rows = useMemo(() => (state ? sourceRows(state) : []), [state]);
  const columns = useMemo(() => sourceColumns(text), [text]);
  const table = useSettingsTable({
    rows,
    columns,
    cellValues: (row: SourceRow, column) => sourceCellValues(row, column, text),
    sortValue: (row: SourceRow, column) => sourceSortValue(row, column, text),
    searchTexts: (row: SourceRow) => sourceSearchTexts(row, text),
    initialSort: 'group',
  });
  const shown = table.shown;
  const access = state?.policy ?? state?.access_policy ?? null;
  const accessHref = access ? ownerHref(access.owner_scope, access.id) : null;
  const selection = useRowSelection(useMemo(() => shown.map((row) => row.id), [shown]));
  const offeredCount = rows.filter((row) => row.offered).length;

  /** One write of the offer for `changes`, then what it did said in `done`. */
  const save = async (changes: Record<string, boolean>, done: string) => {
    if (Object.keys(changes).length === 0) {
      setNotice(done);
      return;
    }
    setSaving(true);
    setNotice('');
    try {
      setState(await api.saveSearchSources(target, changes));
      setError('');
      setNotice(done);
    } catch (e) {
      setError(message(e, t('errors.save')));
    } finally {
      setSaving(false);
    }
  };

  const toggle = (row: SourceRow, on: boolean) =>
    void save({ [row.id]: on }, t('notice.toggled', { name: text(row.name), state: on ? 'on' : 'off' }));

  const applyBulk = async (id: string) => {
    const on = id === 'on';
    const changes = sourceBulkChanges(rows, selection.selected, on);
    const count = Object.keys(changes).length;
    await save(changes, t('notice.bulk', { count, state: on ? 'on' : 'off' }));
  };
  const skipped = () => rows.filter((row) => selection.selected.has(row.id) && !row.editable).length;

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(
      sourceExportHeaders(text),
      shown.map((row) => sourceExportRow(row, text)),
      format,
      `search_sources_${date}`,
      pages.item('search'),
    );
  };

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={pages.item('search')}
        // One total: how many sources are offered (the Offered column says which).
        badge={state ? t('badge', { offered: offeredCount, total: rows.length }) : undefined}
        description={t.rich('description', {
          target: newOrganizations ? 'new' : 'organization',
          policy: accessHref && access ? 'yes' : 'no',
          name: access?.name ?? '',
          link: (chunks) => <Link href={accessHref ?? ''}>{chunks}</Link>,
        })}
        actions={<UsersExportMenu onExport={exportShown} disabled={shown.length === 0} />}
      />

      {pickerPrefix ? (
        <div className="-mt-3 flex flex-wrap items-center justify-start gap-4" data-policy-picker="">
          {pickerPrefix}
        </div>
      ) : null}

      {error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {error}
        </Notice>
      )}
      {state && !state.editable && (
        <Notice>{access ? t('readOnly', { name: access.name }) : t('noPolicy')}</Notice>
      )}
      <StatusLine marker="search-notice">{notice}</StatusLine>

      {!state ? (
        !error && <Loading label={t('loading')} />
      ) : (
        <div className="space-y-4">
          <SettingsTableToolbar
            search={table.search}
            onSearchChange={table.setSearch}
            searchPlaceholder={t('searchPlaceholder')}
            meta={<SettingsTableClear table={table} />}
          />
          <BulkBar
            selection={selection}
            noun={t('bulk.noun')}
            plural={t('bulk.plural')}
            actions={bulkActions}
            onApply={applyBulk}
            skippedFor={skipped}
            change={ts('bulk.change')}
            disabled={saving}
          />
          <div className="org-settings-users-table-wrap">
            <table className="org-settings-users-table">
              <SettingsTableHead
                table={table}
                leading={
                  <SelectAllCell
                    selection={selection}
                    keys={shown.filter((row) => row.editable).map((row) => row.id)}
                    noun={t('bulk.noun')}
                    disabled={saving}
                  />
                }
              />
              <tbody>
                {shown.length === 0 && <SettingsTableNoMatch colSpan={columns.length + 1} noun={t('bulk.plural')} />}
                {table.paged.pageRows.map((row) => {
                  const note = sourceNote(row);
                  const name = text(row.name);
                  const description = sourceDescription(row, text);
                  return (
                    <tr key={row.id} data-source={row.id} className="align-top">
                      <SelectRowCell selection={selection} rowKey={row.id} label={name} disabled={saving || !row.editable} />
                      <td>
                        <div className="flex items-center gap-3">
                          <div className="flex h-8 w-8 shrink-0 items-center justify-center bg-muted">
                            <TopicIcon name={row.icon} />
                          </div>
                          <div className="min-w-0">
                            <div className="font-medium">{name}</div>
                            <div dir="auto" className="truncate text-xs text-muted-foreground own-direction" title={description}>
                              {description}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td>
                        <Badge variant="outline">{text(scopeGroupLabel(row.group))}</Badge>
                      </td>
                      <td className="text-muted-foreground">{text(entryTypeLabel(row.type))}</td>
                      <td>
                        <Checkbox
                          checked={row.offered}
                          disabled={!row.editable || saving || (!row.offered && row.closedBy !== null)}
                          aria-label={t('offerLabel', { name })}
                          data-offered={row.id}
                          onCheckedChange={(checked) => toggle(row, checked)}
                        />
                        {note ? <p className="workspace-features-note">{text(note)}</p> : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
      <TablePager total={shown.length} paged={table.paged} />
    </div>
  );
}
