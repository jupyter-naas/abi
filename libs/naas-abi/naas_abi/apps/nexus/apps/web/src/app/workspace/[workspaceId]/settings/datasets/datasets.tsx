'use client';

import { StatusLine } from '@/components/ui/status-line';
import Link from 'next/link';
import { Fragment, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { AlertCircle, ChevronDown, ChevronRight } from 'lucide-react';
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
  DATASET_COLUMNS,
  DATASET_EXPORT_HEADERS,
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

function message(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

/** The batch actions: offer the namespaces selected, or take them back. */
const BULK_ACTIONS = onOffActions({ on: 'Offer', off: 'Take back' }, (on) =>
  on ? 'Their datasets come back, in one save.' : 'Their datasets are hidden, agents included, in one save.'
);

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
  const [state, setState] = useState<DatasetsState | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [saving, setSaving] = useState(false);
  // The namespaces unfolded (their datasets shown under them), as Access › Modules' modules.
  const [open, setOpen] = useState<Record<string, boolean>>({});

  const load = useCallback(async () => {
    try {
      setState(await api.read(target, policyId));
      setError('');
    } catch (e) {
      setError(message(e, 'Could not read the datasets.'));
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
  const table = useSettingsTable({
    rows,
    columns: DATASET_COLUMNS,
    cellValues: datasetCellValues,
    sortValue: datasetSortValue,
    searchTexts: datasetSearchTexts,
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
  const save = async (changes: Record<string, boolean>, done: string) => {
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
      setError(message(e, 'Could not save.'));
    } finally {
      setSaving(false);
    }
  };

  // A workspace's own page gives and takes back; elsewhere, offering reopens and closes.
  const gives = !!state?.gives;
  const toggle = (row: DatasetRow, on: boolean) =>
    void save(
      { [row.namespace]: on },
      `${row.namespace}: ${on ? (gives && row.source !== 'shared' ? 'given whole' : 'offered whole') : gives && row.given ? 'taken back' : 'not offered'}.`
    );
  /** One dataset of an offered namespace, closed or reopened alone (as a module's item). */
  const toggleDataset = (row: DatasetRow, name: string, on: boolean) =>
    void save({ [datasetKey(row.namespace, name)]: on }, `${row.namespace}.${name}: ${on ? 'offered' : 'not offered'}.`);

  const applyBulk = async (id: string) => {
    const on = id === 'on';
    const changes = { ...bulkChanges(rows, selection.selected, on), ...bulkDatasetChanges(rows, selection.selected, on) };
    const count = Object.keys(changes).length;
    await save(changes, `${count} namespace${count === 1 ? '' : 's'} ${on ? 'offered' : 'taken back'}.`);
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
    downloadTableExport(DATASET_EXPORT_HEADERS, shown.map(datasetExportRow), format, `datasets_${date}`, 'Datasets');
  };

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title="Datasets"
        // One total: how many namespaces (the Offered column says which are used).
        badge={state ? `${rows.length} namespace${rows.length === 1 ? '' : 's'}` : undefined}
        description={
          <>
            The datasets{' '}
            {newOrganizations
              ? 'a new organization starts offering its workspaces (a copy, made once)'
              : org
                ? 'the workspaces of this organization may use'
                : 'this workspace uses'}
            , by namespace
            {accessHref && access ? (
              <>
                {' '}
                (<Link href={accessHref}>{access.name}</Link>)
              </>
            ) : null}
            .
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
          {error}
        </Notice>
      )}
      <StatusLine marker="datasets-notice">{notice}</StatusLine>
      {state?.error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {state.error}
        </Notice>
      )}

      {!state ? (
        !error && <Loading label="Loading datasets…" />
      ) : rows.length === 0 ? (
        <EmptyState framed title="No dataset namespace." />
      ) : (
        <div className="space-y-4">
          <SettingsTableToolbar
            search={table.search}
            onSearchChange={table.setSearch}
            searchPlaceholder="Search namespace, offered, not offered…"
            // No count above the search: the badge says how many, the pager how many are shown.
            meta={<SettingsTableClear table={table} />}
          />
          <BulkBar
            selection={selection}
            // Namespaces, datasets (`<namespace>/<name>`), or both: items.
            noun={(() => {
              const keys = [...selection.selected];
              if (keys.every((key) => !key.includes('/'))) return 'namespace';
              return keys.every((key) => key.includes('/')) ? 'dataset' : 'item';
            })()}
            actions={BULK_ACTIONS}
            onApply={applyBulk}
            skippedFor={skipped}
            change="this change"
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
                    noun="item"
                    disabled={saving}
                  />
                }
              />
              <tbody>
                {shown.length === 0 && <SettingsTableNoMatch colSpan={DATASET_COLUMNS.length + 1} noun="namespaces" />}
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
                            aria-label={`${unfolded ? 'Fold' : 'Unfold'} the datasets of ${row.namespace}`}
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
                        {sourceLabel(row)}
                      </td>
                      <td>
                        <span className="inline-flex items-center gap-2">
                          <Checkbox
                            checked={on}
                            disabled={!rowSwitchable(row) || saving}
                            aria-label={`Offer all of ${row.namespace}`}
                            data-offered={row.namespace}
                            onCheckedChange={(checked) => toggle(row, checked)}
                          />
                          <span className="text-xs text-muted-foreground" data-namespace-summary="">
                            {namespaceSummary(row)}
                          </span>
                        </span>
                        {note ? <p className="workspace-features-note">{note}</p> : null}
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
                              aria-label={`Offer ${row.namespace}.${dataset.name}`}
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
