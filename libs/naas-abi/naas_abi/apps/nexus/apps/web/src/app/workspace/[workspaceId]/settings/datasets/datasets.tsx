'use client';

import { StatusLine } from '@/components/ui/status-line';
import Link from 'next/link';
import { Fragment, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { AlertCircle, ChevronDown, ChevronRight } from 'lucide-react';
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
import { createDatasetsOfferApi, type DatasetsOfferApi } from './datasets-api';
import {
  DATASET_COLUMN_IDS,
  DATASET_EXPORT_COLUMNS,
  bulkChanges,
  datasetCellValues,
  datasetExportRow,
  datasetSearchTexts,
  bulkDatasetChanges,
  datasetKey,
  datasetSortValue,
  datasetSwitchable,
  namespaceSummary,
  rowNote,
  rowSwitchable,
  sourceLabel,
  type DatasetRow,
  type DatasetsState,
} from './datasets-model';

const DEFAULT_API = createDatasetsOfferApi();

function message(error: unknown, fallback: Message): Text {
  return error instanceof Error && error.message ? error.message : fallback;
}

/**
 * Settings › Datasets: the datasets a workspace uses (or, on an organization, that its workspaces
 * may use), by namespace, laid out as Settings › Users; a namespace unfolds its datasets, as a
 * module its items in Access › Modules. On a workspace's own page, each row says why it is used
 * (its own, shared, given): checking gives a namespace (the platform admin's: who holds it),
 * unchecking takes a given one back or closes a shared one; its own is always used. Elsewhere
 * unchecking closes a namespace in "<W> access" ("<O> access"); a namespace closed above stays
 * read-only. A namespace's label and description are the deployment's (`dataset_namespaces`). A table of switches: each change is
 * saved at once, and said; the namespaces selected change together, asked first.
 */
export function DatasetsOffer({
  target,
  policyId = null,
  api = DEFAULT_API,
  pickerPrefix,
}: {
  target: string;
  /** The policy picked atop the page (`?policy=`); "<W> access" when null. */
  policyId?: string | null;
  api?: DatasetsOfferApi;
  /** Platform settings › Access: the Organization picker (an organization, or New organizations).; a
   *  workspace's Settings: its Policy picker (`WorkspacePolicyPicker`). */
  pickerPrefix?: ReactNode;
}) {
  const t = useTranslations('settings.workspace.datasets');
  const text = useText();
  const pages = useWorkspaceSettingsText();
  /** The batch actions: offer the namespaces selected, or take them back. */
  const bulkActions = useMemo(
    () => onOffActions({ on: t('bulk.offer'), off: t('bulk.takeBack') }, (on) => (on ? t('bulk.onDetail') : t('bulk.offDetail'))),
    [t]
  );
  const [state, setState] = useState<DatasetsState | null>(null);
  const [error, setError] = useState<Text>('');
  const [notice, setNotice] = useState<Text>('');
  const [saving, setSaving] = useState(false);
  // The namespaces unfolded (their datasets shown under them), as Access › Modules' modules.
  const [open, setOpen] = useState<Record<string, boolean>>({});

  const load = useCallback(async () => {
    try {
      setState(await api.read(target, policyId));
      setError('');
    } catch (e) {
      setError(message(e, msg('settings.workspace.datasets.errors.read')));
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
  const columns = useMemo(() => DATASET_COLUMN_IDS.map((id) => ({ id, label: t(`columns.${id}`) })), [t]);
  const table = useSettingsTable({
    rows,
    columns,
    cellValues: (row, column) => datasetCellValues(row, column, text),
    sortValue: (row, column) => datasetSortValue(row, column, text),
    searchTexts: (row) => datasetSearchTexts(row, text),
    initialSort: 'namespace',
  });
  const shown = table.shown;
  // The policy set here: the one picked atop the page, else "<W> access".
  const access = state?.policy ?? state?.access_policy ?? null;
  const accessHref = access ? ownerHref(access.owner_scope, access.id) : null;
  // The namespaces checked for a batch change (the rows shown: select all takes them).
  /** Whether a namespace shows its datasets: unfolded, or a search on. */
  const isUnfolded = (row: DatasetRow) =>
    (row.datasets ?? []).length > 0 && (!!open[row.namespace] || table.search.trim().length > 0);
  // The rows checked for a batch change: the namespaces shown, and the datasets of those unfolded.
  const selectable = useMemo(
    () =>
      shown.flatMap((row) => [
        row.namespace,
        ...(isUnfolded(row) ? (row.datasets ?? []).map((dataset) => datasetKey(row.namespace, dataset.name)) : []),
      ]),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [shown, open, table.search]
  );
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
      setError(message(e, msg('settings.workspace.datasets.errors.save')));
    } finally {
      setSaving(false);
    }
  };

  // A workspace's own page gives and takes back; elsewhere, offering reopens and closes.
  const gives = !!state?.gives;
  const toggle = (row: DatasetRow, on: boolean) =>
    void save(
      { [row.namespace]: on },
      msg('settings.workspace.datasets.saved', {
        name: row.namespace,
        state: on
          ? gives && row.source !== 'shared'
            ? 'givenWhole'
            : 'offeredWhole'
          : gives && row.given
            ? 'takenBack'
            : 'notOffered',
      })
    );
  /** One dataset of an offered namespace, closed or reopened alone (as a module's item). */
  const toggleDataset = (row: DatasetRow, name: string, on: boolean) =>
    void save(
      { [datasetKey(row.namespace, name)]: on },
      msg('settings.workspace.datasets.saved', { name: `${row.namespace}.${name}`, state: on ? 'offered' : 'notOffered' })
    );

  const applyBulk = async (id: string) => {
    const on = id === 'on';
    const changes = { ...bulkChanges(rows, selection.selected, on), ...bulkDatasetChanges(rows, selection.selected, on) };
    const count = Object.keys(changes).length;
    await save(changes, msg('settings.workspace.datasets.bulkSaved', { count, on: String(on) }));
  };
  /** The selected namespaces a batch change does not fit: those that cannot change here. */
  const skipped = () =>
    rows.filter((row) => selection.selected.has(row.namespace) && !rowSwitchable(row)).length +
    rows.flatMap((row) =>
      (row.datasets ?? []).filter(
        (dataset) => selection.selected.has(datasetKey(row.namespace, dataset.name)) && !datasetSwitchable(row, dataset)
      )
    ).length;

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    const headers = DATASET_EXPORT_COLUMNS.map((id) => t(`columns.${id}`));
    downloadTableExport(
      headers,
      shown.map((row) => datasetExportRow(row, text)),
      format,
      `datasets_${date}`,
      pages.item('datasets')
    );
  };

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={pages.item('datasets')}
        // One total: how many namespaces (the Offered column says which are used).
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
        actions={
          <>
            <UsersExportMenu onExport={exportShown} disabled={shown.length === 0} />
          </>
        }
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
      <StatusLine marker="datasets-notice">{text(notice)}</StatusLine>
      {state?.error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {state.error}
        </Notice>
      )}

      {!state ? (
        !error && <Loading label={t('loading')} />
      ) : rows.length === 0 ? (
        <EmptyState framed title={t('empty')} />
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
            // Namespaces, datasets (`<namespace>/<name>`), or both: items.
            noun={(() => {
              const keys = [...selection.selected];
              if (keys.every((key) => !key.includes('/'))) return t('nouns.namespace');
              return keys.every((key) => key.includes('/')) ? t('nouns.dataset') : t('nouns.item');
            })()}
            plural={(() => {
              const keys = [...selection.selected];
              if (keys.every((key) => !key.includes('/'))) return t('plurals.namespace');
              return keys.every((key) => key.includes('/')) ? t('plurals.dataset') : t('plurals.item');
            })()}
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
                    // The namespaces shown, and the datasets of those unfolded, that may change.
                    keys={shown.flatMap((row) => [
                      ...(rowSwitchable(row) ? [row.namespace] : []),
                      ...(isUnfolded(row)
                        ? (row.datasets ?? [])
                            .filter((dataset) => datasetSwitchable(row, dataset))
                            .map((dataset) => datasetKey(row.namespace, dataset.name))
                        : []),
                    ])}
                    noun={t('nouns.item')}
                    disabled={saving}
                  />
                }
              />
              <tbody>
                {shown.length === 0 && <SettingsTableNoMatch colSpan={DATASET_COLUMN_IDS.length + 1} noun={t('plurals.namespace')} />}
                {table.paged.pageRows.map((row) => {
                  const on = row.offered;
                  const note = rowNote(row);
                  const names = row.datasets ?? [];
                  // A search opens the namespaces it finds (their datasets match it too).
                  const unfolded = isUnfolded(row);
                  return (
                    <Fragment key={row.namespace}>
                    <tr data-namespace={row.namespace} className="align-top">
                      <SelectRowCell
                        selection={selection}
                        rowKey={row.namespace}
                        label={row.namespace}
                        disabled={saving || !rowSwitchable(row)}
                      />
                      <td>
                        {names.length > 0 ? (
                          <button
                            type="button"
                            className="access-offer-expand access-offer-expand-label font-medium text-foreground"
                            aria-expanded={unfolded}
                            aria-label={t('fold', { open: String(unfolded), name: row.namespace })}
                            data-action="datasets"
                            onClick={() => setOpen((current) => ({ ...current, [row.namespace]: !unfolded }))}
                          >
                            {unfolded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                            {row.namespace}
                          </button>
                        ) : (
                          <span className="font-medium text-foreground">{row.namespace}</span>
                        )}
                        {row.label || row.description ? (
                          <p className="workspace-features-note" data-namespace-about={row.namespace}>
                            {[row.label, row.description].filter(Boolean).join(' · ')}
                          </p>
                        ) : null}
                      </td>
                      <td className="tabular-nums text-muted-foreground">{row.tables}</td>
                      <td className="text-xs text-muted-foreground" data-namespace-source={row.namespace}>
                        {text(sourceLabel(row))}
                      </td>
                      <td>
                        <span className="inline-flex items-center gap-2">
                          <Checkbox
                            checked={on}
                            disabled={!rowSwitchable(row) || saving}
                            aria-label={t('offerAll', { name: row.namespace })}
                            data-offered={row.namespace}
                            onCheckedChange={(checked) => toggle(row, checked)}
                          />
                          <span className="text-xs text-muted-foreground" data-namespace-summary="">
                            {text(namespaceSummary(row))}
                          </span>
                        </span>
                        {note ? <p className="workspace-features-note">{text(note)}</p> : null}
                      </td>
                    </tr>
                    {/* Its datasets, one step in, each offered or not (while its namespace is). */}
                    {unfolded &&
                      names.map((dataset) => (
                        <tr key={dataset.name} data-namespace-dataset={`${row.namespace}.${dataset.name}`} className="align-top">
                          <SelectRowCell
                            selection={selection}
                            rowKey={datasetKey(row.namespace, dataset.name)}
                            label={`${row.namespace}.${dataset.name}`}
                            disabled={saving || !datasetSwitchable(row, dataset)}
                          />
                          <td className="access-offer-indent-1 text-sm text-foreground">{dataset.name}</td>
                          <td />
                          <td />
                          <td>
                            <Checkbox
                              checked={dataset.offered}
                              disabled={!datasetSwitchable(row, dataset) || saving}
                              aria-label={t('offerItem', { name: `${row.namespace}.${dataset.name}` })}
                              data-offered-dataset={datasetKey(row.namespace, dataset.name)}
                              onCheckedChange={(checked) => toggleDataset(row, dataset.name, checked)}
                            />
                            {dataset.reason ? <p className="workspace-features-note">{dataset.reason}</p> : null}
                          </td>
                        </tr>
                      ))}
                    </Fragment>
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
