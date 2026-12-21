'use client';

import { StatusLine } from '@/components/ui/status-line';
import Link from 'next/link';
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { AlertCircle } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import '@/components/access/offer/offer.css';
import { ownerHref } from '@/components/access/policies/policy-owners';
import { Checkbox } from '@/components/ui/checkbox';
import { BulkBar, SelectAllCell, SelectRowCell, onOffActions, useRowSelection } from '@/components/settings/bulk-access';
import { SettingsPageHeader, SettingsTableToolbar } from '@/components/settings/settings-ui';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { Notice } from '@/components/ui/notice';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import { isNewOrganizationsTarget, isOrgOfferTarget } from '@/lib/access-model/target';
import { createVectorsOfferApi, type VectorsOfferApi } from './vectors-offer-api';
import {
  VECTOR_OFFER_COLUMN_IDS,
  VECTOR_OFFER_EXPORT_COLUMNS,
  bulkChanges,
  rowNote,
  rowSwitchable,
  vectorOfferCellValues,
  vectorOfferExportRow,
  vectorOfferSearchTexts,
  type VectorOfferRow,
  type VectorsOfferState,
} from './vectors-offer-model';

const DEFAULT_API = createVectorsOfferApi();

function message(error: unknown, fallback: Message): Text {
  return error instanceof Error && error.message ? error.message : fallback;
}

/** The batch actions: offer the collections selected, or take them back. */


/**
 * Settings › Vectors: the vector collections of no workspace (the platform's) a workspace uses
 * (or, on an organization, that its workspaces may use), laid out as Settings › Users, as Settings ›
 * Datasets. Unchecking closes a collection in "<W> access" ("<O> access"); one closed above stays
 * read-only. The workspace's own collections are not listed: no offer closes them. A table of
 * switches: each change is saved at once, and said; the collections selected change together.
 */
export function VectorsOffer({
  target,
  policyId = null,
  api = DEFAULT_API,
  pickerPrefix,
}: {
  target: string;
  /** The policy picked atop the page (`?policy=`); "<W> access" when null. */
  policyId?: string | null;
  api?: VectorsOfferApi;
  /** Platform settings › Access: the Organization picker (an organization, or New organizations).; a
   *  workspace's Settings: its Policy picker (`WorkspacePolicyPicker`). */
  pickerPrefix?: ReactNode;
}) {
  const t = useTranslations('settings.workspace.vectors');
  const text = useText();
  const pages = useWorkspaceSettingsText();
  /** The batch actions: offer the collections selected, or take them back. */
  const bulkActions = useMemo(
    () => onOffActions({ on: t('bulk.offer'), off: t('bulk.takeBack') }, (on) => (on ? t('bulk.onDetail') : t('bulk.offDetail'))),
    [t]
  );
  const [state, setState] = useState<VectorsOfferState | null>(null);
  const [error, setError] = useState<Text>('');
  const [notice, setNotice] = useState<Text>('');
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      setState(await api.read(target, policyId));
      setError('');
    } catch (e) {
      setError(message(e, msg('settings.workspace.vectors.errors.read')));
    }
  }, [api, target, policyId]);

  useEffect(() => {
    setState(null);
    setNotice('');
    void load();
  }, [load]);

  const org = isOrgOfferTarget(target);
  const newOrganizations = isNewOrganizationsTarget(target);
  const rows = useMemo(() => state?.rows ?? [], [state]);
  const columns = useMemo(() => VECTOR_OFFER_COLUMN_IDS.map((id) => ({ id, label: t(`columns.${id}`) })), [t]);
  const table = useSettingsTable({
    rows,
    columns,
    cellValues: (row, column) => vectorOfferCellValues(row, column, text),
    searchTexts: (row) => vectorOfferSearchTexts(row, text),
    initialSort: 'collection',
  });
  const shown = table.shown;
  // The policy set here: the one picked atop the page, else "<W> access".
  const access = state?.policy ?? state?.access_policy ?? null;
  const accessHref = access ? ownerHref(access.owner_scope, access.id) : null;
  const selectable = useMemo(() => shown.map((row) => row.collection), [shown]);
  const selection = useRowSelection(selectable);

  /** One write of the offer for `changes`, then what it did said in `done`. */
  const save = async (changes: Record<string, boolean>, done: Text) => {
    if (Object.keys(changes).length === 0) {
      setNotice(done);
      return;
    }
    setSaving(true);
    setNotice('');
    try {
      setState(await api.save(target, changes, policyId));
      setError('');
      setNotice(done);
    } catch (e) {
      setError(message(e, msg('settings.workspace.vectors.errors.save')));
    } finally {
      setSaving(false);
    }
  };

  const toggle = (row: VectorOfferRow, on: boolean) =>
    void save(
      { [row.collection]: on },
      msg('settings.workspace.vectors.saved', {
        name: row.collection,
        state: on ? (state?.gives && !row.given ? 'given' : 'offered') : state?.gives ? 'takenBack' : 'notOffered',
      })
    );

  const applyBulk = async (id: string) => {
    const on = id === 'on';
    const changes = bulkChanges(rows, selection.selected, on);
    const count = Object.keys(changes).length;
    await save(changes, msg('settings.workspace.vectors.bulkSaved', { count, on: String(on) }));
  };
  const skipped = () => rows.filter((row) => selection.selected.has(row.collection) && !rowSwitchable(row)).length;

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    const headers = VECTOR_OFFER_EXPORT_COLUMNS.map((id) => t(`columns.${id}`));
    downloadTableExport(
      headers,
      shown.map((row) => vectorOfferExportRow(row, text)),
      format,
      `vectors_${date}`,
      pages.item('vectors')
    );
  };

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={pages.item('vectors')}
        // One total: how many collections (the Offered column says which are used).
        badge={state ? t('count', { count: rows.length }) : undefined}
        description={
          <>
            {t.rich('description', {
              target: newOrganizations ? 'newOrganizations' : org ? 'organization' : 'workspace',
              access: accessHref && access ? 'yes' : 'no',
              name: access?.name ?? '',
              link: (chunks) => (accessHref ? <Link href={accessHref}>{chunks}</Link> : chunks),
            })}
          </>
        }
        actions={<UsersExportMenu onExport={exportShown} disabled={shown.length === 0} />}
      />

      {/* The Organization picker of Platform settings › Access, or a workspace's Policy picker, under
          the page's words, at its left. */}
      {pickerPrefix ? (
        <div className="-mt-3 flex flex-wrap items-center justify-start gap-4" data-policy-picker="">
          {pickerPrefix}
        </div>
      ) : null}

      {error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {text(error)}
        </Notice>
      )}
      <StatusLine marker="vectors-notice">{text(notice)}</StatusLine>
      {state?.error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {state.error}
        </Notice>
      )}

      {!state ? (
        !error && <Loading label={t('loading')} />
      ) : rows.length === 0 ? (
        <EmptyState framed title={t('empty.title')} description={t('empty.description')} />
      ) : (
        <div className="space-y-4">
          <SettingsTableToolbar
            search={table.search}
            onSearchChange={table.setSearch}
            searchPlaceholder={t('searchPlaceholder')}
            // No count above the search: the badge says how many, the pager how many are shown.
            meta={<SettingsTableClear table={table} />}
          />
          <BulkBar
            selection={selection}
            noun={t('noun')}
            plural={t('plural')}
            actions={bulkActions}
            onApply={applyBulk}
            skippedFor={skipped}
            change={t('thisChange')}
            disabled={saving}
          />
          <div className="org-settings-users-table-wrap">
            <table className="org-settings-users-table">
              <SettingsTableHead
                table={table}
                leading={
                  <SelectAllCell
                    selection={selection}
                    keys={shown.filter(rowSwitchable).map((row) => row.collection)}
                    noun={t('noun')}
                    disabled={saving}
                  />
                }
              />
              <tbody>
                {shown.length === 0 && <SettingsTableNoMatch colSpan={VECTOR_OFFER_COLUMN_IDS.length + 1} noun={t('plural')} />}
                {table.paged.pageRows.map((row) => {
                  const note = rowNote(row);
                  return (
                    <tr key={row.collection} data-collection={row.collection} className="align-top">
                      <SelectRowCell
                        selection={selection}
                        rowKey={row.collection}
                        label={row.collection}
                        disabled={saving || !rowSwitchable(row)}
                      />
                      <td>
                        <span className="font-medium text-foreground">{row.collection}</span>
                      </td>
                      <td>
                        <Checkbox
                          checked={row.offered}
                          disabled={!rowSwitchable(row) || saving}
                          aria-label={t('offerItem', { name: row.collection })}
                          data-offered={row.collection}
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
