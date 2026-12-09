'use client';

import Link from 'next/link';
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { AlertCircle } from 'lucide-react';
import { ownerHref } from '@/components/access/policies/policy-owners';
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
import { Checkbox } from '@/components/ui/checkbox';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { Notice } from '@/components/ui/notice';
import { isNewOrganizationsTarget } from '@/lib/access-model/target';
import { createOfferApi, type OfferApi, type OfferState, type OntologyRow } from '@/lib/access-model/workspace-offer';
import {
  ONTOLOGY_COLUMNS,
  ONTOLOGY_EXPORT_HEADERS,
  ontologyBulkChanges,
  ontologyCellValues,
  ontologyExportRow,
  ontologyNote,
  ontologyOpens,
  ontologySearchTexts,
} from './ontologies-offer-model';

const DEFAULT_API = createOfferApi();

function message(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

/** The batch actions: offer the files selected, or take them back. */
const BULK_ACTIONS = onOffActions({ on: 'Offer', off: 'Take back' }, (on) =>
  on ? 'Their workspaces may offer them, in one save.' : 'No workspace reads them any more, in one save.'
);

/**
 * Features › Ontologies above a workspace (#1913): the ontology files the workspaces of an
 * organization may offer ("<O> offer", Organization settings), the platform's limit on it ("<O>
 * access") or what a new organization starts offering (Platform settings, picked atop): every file
 * (the ones added later too) or those named, laid out as a workspace's Ontologies. A table of
 * switches: each change is saved at once, and said; the files selected change together. One a
 * policy above closes shows closed.
 */
export function OntologiesOffer({
  target,
  pickerPrefix,
  api = DEFAULT_API,
}: {
  /** `org:<id>`, `org-limit:<id>` or `new-organizations` (`lib/access-model/target`). */
  target: string;
  /** Platform settings: the Organization picker (an organization, or New organizations). */
  pickerPrefix?: ReactNode;
  api?: OfferApi;
}) {
  const [state, setState] = useState<OfferState | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      setState(await api.read(target));
      setError('');
    } catch (e) {
      setError(message(e, 'Could not read the ontology files.'));
    }
  }, [api, target]);

  useEffect(() => {
    setState(null);
    setNotice('');
    void load();
  }, [load]);

  const newOrganizations = isNewOrganizationsTarget(target);
  const part = state?.ontologies ?? null;
  const rows = useMemo(() => part?.rows ?? [], [part]);
  const table = useSettingsTable({
    rows,
    columns: ONTOLOGY_COLUMNS,
    cellValues: ontologyCellValues,
    searchTexts: ontologySearchTexts,
    initialSort: 'name',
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
      setState(await api.saveOntologies(target, changes));
      setError('');
      setNotice(done);
    } catch (e) {
      setError(message(e, 'Could not save.'));
    } finally {
      setSaving(false);
    }
  };

  const toggle = (row: OntologyRow, on: boolean) =>
    void save({ [row.id]: on }, `${row.label}: ${on ? 'offered' : 'not offered'}.`);

  const applyBulk = async (id: string) => {
    const on = id === 'on';
    const changes = ontologyBulkChanges(rows, selection.selected, on);
    const count = Object.keys(changes).length;
    await save(changes, `${count} ontolog${count === 1 ? 'y' : 'ies'} ${on ? 'offered' : 'taken back'}.`);
  };
  const skipped = () => rows.filter((row) => selection.selected.has(row.id) && !row.editable).length;

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(ONTOLOGY_EXPORT_HEADERS, shown.map(ontologyExportRow), format, `ontologies_${date}`, 'Ontologies');
  };

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title="Ontologies"
        badge={part ? (part.every ? `Every file · ${rows.length}` : `${offeredCount} of ${rows.length} files`) : undefined}
        description={
          <>
            The ontology files{' '}
            {newOrganizations
              ? 'a new organization starts offering its workspaces (a copy, made once)'
              : 'the workspaces of this organization may offer'}
            {accessHref && access ? (
              <>
                {' '}
                (<Link href={accessHref}>{access.name}</Link>)
              </>
            ) : null}
            . {part?.every ? 'Every file, the ones added later too: taking one back names the others.' : 'Each workspace picks among them.'}
          </>
        }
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
      {part?.error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {part.error}
        </Notice>
      )}
      {state && !state.editable && (
        <Notice>{access ? `Read-only: IAM does not let you change ${access.name}.` : 'No access policy yet.'}</Notice>
      )}
      {notice && (
        <p className="text-xs text-muted-foreground" role="status" data-ontologies-notice="">
          {notice}
        </p>
      )}

      {!state ? (
        !error && <Loading label="Loading ontologies…" />
      ) : !part || (rows.length === 0 && !part.error) ? (
        <EmptyState framed title="No ontology file is listed on this deployment." />
      ) : (
        <div className="space-y-4">
          <SettingsTableToolbar
            search={table.search}
            onSearchChange={table.setSearch}
            searchPlaceholder="Search ontologies, modules…"
            meta={<SettingsTableClear table={table} />}
          />
          <BulkBar
            selection={selection}
            noun="ontology"
            plural="ontologies"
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
                    keys={shown.filter((row) => row.editable).map((row) => row.id)}
                    noun="ontology"
                    disabled={saving}
                  />
                }
              />
              <tbody>
                {shown.length === 0 && <SettingsTableNoMatch colSpan={ONTOLOGY_COLUMNS.length + 1} noun="ontologies" />}
                {table.paged.pageRows.map((row) => {
                  const note = ontologyNote(row);
                  return (
                    <tr key={row.id} data-ontology={row.id} className="align-top">
                      <SelectRowCell selection={selection} rowKey={row.id} label={row.label} disabled={saving || !row.editable} />
                      <td>
                        <span className="font-medium text-foreground">{row.label}</span>
                        <p className="font-mono text-xs text-muted-foreground">{row.id}</p>
                      </td>
                      <td className="text-muted-foreground">{row.module ?? ''}</td>
                      <td>
                        <Checkbox
                          checked={row.offered}
                          disabled={saving || (row.offered ? !row.editable : !ontologyOpens(row))}
                          aria-label={`Offer ${row.label}`}
                          data-offered={row.id}
                          onCheckedChange={(checked) => toggle(row, checked)}
                        />
                        {note ? <p className="workspace-features-note">{note}</p> : null}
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
