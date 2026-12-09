'use client';

import Link from 'next/link';
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { AlertCircle } from 'lucide-react';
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
  SOURCE_COLUMNS,
  SOURCE_EXPORT_HEADERS,
  sourceBulkChanges,
  sourceCellValues,
  sourceExportRow,
  sourceNote,
  sourceRows,
  sourceSearchTexts,
  sourceSortValue,
  type SourceRow,
} from './search-sources-offer-model';

const DEFAULT_API = createOfferApi();

function message(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

/** The batch actions: offer the sources selected, or take them back. */
const BULK_ACTIONS = onOffActions({ on: 'Offer', off: 'Take back' }, (on) =>
  on ? 'Their workspaces may offer them to their search, in one save.' : 'No workspace searches them any more, in one save.'
);

/**
 * Features › Search above a workspace (#1913): the search sources the workspaces of an
 * organization may offer ("<O> offer", Organization settings), the platform's limit on it ("<O>
 * access") or what a new organization starts offering (Platform settings, picked atop), laid out as
 * a workspace's Search (its topics are a workspace's own). A table of switches: each change is
 * saved at once, and said; the sources selected change together. One a policy above closes shows
 * closed.
 */
export function SearchSourcesOffer({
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
      setError(message(e, 'Could not read the search sources.'));
    }
  }, [api, target]);

  useEffect(() => {
    setState(null);
    setNotice('');
    void load();
  }, [load]);

  const newOrganizations = isNewOrganizationsTarget(target);
  const rows = useMemo(() => (state ? sourceRows(state) : []), [state]);
  const table = useSettingsTable({
    rows,
    columns: SOURCE_COLUMNS,
    cellValues: sourceCellValues,
    sortValue: sourceSortValue,
    searchTexts: sourceSearchTexts,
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
      setError(message(e, 'Could not save.'));
    } finally {
      setSaving(false);
    }
  };

  const toggle = (row: SourceRow, on: boolean) =>
    void save({ [row.id]: on }, `${row.name}: ${on ? 'offered' : 'not offered'}.`);

  const applyBulk = async (id: string) => {
    const on = id === 'on';
    const changes = sourceBulkChanges(rows, selection.selected, on);
    const count = Object.keys(changes).length;
    await save(changes, `${count} source${count === 1 ? '' : 's'} ${on ? 'offered' : 'taken back'}.`);
  };
  const skipped = () => rows.filter((row) => selection.selected.has(row.id) && !row.editable).length;

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(SOURCE_EXPORT_HEADERS, shown.map(sourceExportRow), format, `search_sources_${date}`, 'Search');
  };

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title="Search"
        // One total: how many sources are offered (the Offered column says which).
        badge={state ? `${offeredCount} of ${rows.length} sources` : undefined}
        description={
          <>
            The search sources{' '}
            {newOrganizations
              ? 'a new organization starts offering its workspaces (a copy, made once)'
              : 'the workspaces of this organization may offer'}
            {accessHref && access ? (
              <>
                {' '}
                (<Link href={accessHref}>{access.name}</Link>)
              </>
            ) : null}
            . Each workspace picks among them, and keeps its own topics.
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
      {state && !state.editable && (
        <Notice>{access ? `Read-only: IAM does not let you change ${access.name}.` : 'No access policy yet.'}</Notice>
      )}
      {notice && (
        <p className="text-xs text-muted-foreground" role="status" data-search-notice="">
          {notice}
        </p>
      )}

      {!state ? (
        !error && <Loading label="Loading search sources…" />
      ) : (
        <div className="space-y-4">
          <SettingsTableToolbar
            search={table.search}
            onSearchChange={table.setSearch}
            searchPlaceholder="Search features and engines..."
            meta={<SettingsTableClear table={table} />}
          />
          <BulkBar
            selection={selection}
            noun="source"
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
                    noun="source"
                    disabled={saving}
                  />
                }
              />
              <tbody>
                {shown.length === 0 && <SettingsTableNoMatch colSpan={SOURCE_COLUMNS.length + 1} noun="sources" />}
                {table.paged.pageRows.map((row) => {
                  const note = sourceNote(row);
                  return (
                    <tr key={row.id} data-source={row.id} className="align-top">
                      <SelectRowCell selection={selection} rowKey={row.id} label={row.name} disabled={saving || !row.editable} />
                      <td>
                        <div className="flex items-center gap-3">
                          <div className="flex h-8 w-8 shrink-0 items-center justify-center bg-muted">
                            <TopicIcon name={row.icon} />
                          </div>
                          <div className="min-w-0">
                            <div className="font-medium">{row.name}</div>
                            <div className="truncate text-xs text-muted-foreground" title={row.description}>
                              {row.description}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td>
                        <Badge variant="outline">{row.group}</Badge>
                      </td>
                      <td className="text-muted-foreground">{row.type}</td>
                      <td>
                        <Checkbox
                          checked={row.offered}
                          disabled={!row.editable || saving || (!row.offered && row.closedBy !== null)}
                          aria-label={`Offer ${row.name}`}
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
