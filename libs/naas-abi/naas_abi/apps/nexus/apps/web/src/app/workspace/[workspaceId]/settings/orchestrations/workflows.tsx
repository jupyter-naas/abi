'use client';

import { WORKSPACE_PAGE_DESCRIPTIONS } from '@/components/settings/settings-page-descriptions';
import { useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useParams, useSearchParams } from 'next/navigation';
import { Workflow } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { ceilingFor } from '@/components/access/offer/offer-model';
import { ModuleLink } from '@/components/settings/module-link';
import { SettingsPageHeader, SettingsTableToolbar } from '@/components/settings/settings-ui';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { LoadError, Notice } from '@/components/ui/notice';
import { listStatus } from '@/lib/list-status';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import { SelectAllCell, SelectRowCell, useRowSelection } from '@/components/settings/bulk-access';
import { EnableBulkBar, EnabledCell, ModuleItemsStatus } from '@/components/settings/module-items';
import { moduleItemKey } from '@/components/settings/module-items-model';
import { policyOfSearch } from '@/components/settings/settings-policy';
import { useModuleItems } from '@/components/settings/use-module-items';
import { WorkspacePolicyPicker } from '@/components/settings/settings-policy-picker';
import type { OfferKind } from '@/lib/access-model/workspace-offer';
import {
  WORKFLOW_COLUMN_IDS,
  WORKFLOW_EXPORT_COLUMNS,
  fetchWorkflowSettings,
  workflowRows,
  workflowCellValues,
  workflowExportRow,
  workflowKey,
  workflowSearchTexts,
  offeredModules,
  rowsWithinCeiling,
  rowsOfModules,
  type WorkflowEnabledText,
  type WorkflowSetting,
} from './workflows-model';
import { useTranslations } from 'next-intl';
import { msg, UserError, useText, type Text } from '@/i18n/message';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';

const WORKFLOW_KINDS: OfferKind[] = ['workflows', 'pipelines', 'jobs'];

/**
 * Workspace settings › Workflows: the workflows and pipelines of the workspace's modules, laid out
 * as Settings › Users (a search, columns that sort and filter, pages, an export). Every one the
 * modules bring is listed, enabled or not by the policy picked atop the page
 * (`?policy=`): a table of switches, each change saved at once and said, the rows selected
 * enabled or disabled together.
 */
export default function WorkflowsSettingsPage() {
  const t = useTranslations('settings.workspace.orchestrations');
  const tc = useTranslations('common');
  const text = useText();
  const pages = useWorkspaceSettingsText();
  const workspaceId = useParams()?.workspaceId as string | undefined;
  const policyId = policyOfSearch(useSearchParams());
  const [items, setItems] = useState<WorkflowSetting[] | null>(null);
  const [error, setError] = useState<Text>('');

  const load = useCallback(async () => {
    if (!workspaceId) return;
    setError('');
    try {
      setItems(await fetchWorkflowSettings(workspaceId));
    } catch (err) {
      // What was read stays (a read again after a save); a first read that failed is said, not empty.
      setError(
        err instanceof UserError
          ? err.text
          : err instanceof Error
            ? err.message
            : msg('settings.workspace.orchestrations.errors.loadWorkflows')
      );
    }
  }, [workspaceId]);

  useEffect(() => {
    setItems(null);
    void load();
  }, [load]);

  const catalog = useModuleItems({
    workspaceId,
    policyId,
    kinds: WORKFLOW_KINDS,
    // What the caller may run changed: the list is read again.
    onSaved: () => void load(),
  });

  // By module then name: rows that tie on the sorted column keep that order.
  // The modules the workspace offers (Settings › Modules): only their orchestrations are listed.
  const modules = useMemo(() => offeredModules(catalog.offer?.offered), [catalog.offer]);
  const every = useMemo(() => workflowRows(items ?? [], catalog.items), [items, catalog.items]);
  // Within what the organization offers (#1690): what it does not offer is not shown here.
  const all = useMemo(
    () => rowsWithinCeiling(rowsOfModules(every, modules), ceilingFor(catalog.offer, false), catalog.offer?.offered),
    [every, modules, catalog.offer],
  );
  const hidden = every.length - all.length;
  // Until the offer is read, the modules it offers are not known: no partial count (#2064).
  const status = listStatus({
    loading: (items === null && !error) || !catalog.ready,
    error: items === null && error ? text(error) : null,
    count: all.length,
  });
  const columns = useMemo(
    () =>
      WORKFLOW_COLUMN_IDS.map((id) => ({
        id,
        label: id === 'module' ? tc('module') : tc(id),
      })),
    [t, tc]
  );
  const enabled = useMemo<WorkflowEnabledText>(
    () => (item) => (!item || item.offered ? tc('enabled') : tc('disabled')),
    [tc]
  );
  const table = useSettingsTable({
    rows: all,
    columns,
    cellValues: (row, column) => workflowCellValues(row, column, enabled),
    searchTexts: workflowSearchTexts,
    initialSort: 'module',
  });
  const shown = table.shown;
  // The rows shown, checked for a batch change (select all takes them).
  const selectable = useMemo(
    () => shown.flatMap((row) => (row.item ? [moduleItemKey(row.item)] : [])),
    [shown]
  );
  const selection = useRowSelection(selectable);
  const locked = !catalog.editable || catalog.saving;

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    const headers = WORKFLOW_EXPORT_COLUMNS.map((id) =>
      id === 'key' || id === 'module' ? t(`columns.${id}`) : tc(id)
    );
    downloadTableExport(
      headers,
      shown.map((row) => workflowExportRow(row, enabled)),
      format,
      `orchestrations_${date}`,
      pages.item('orchestrations')
    );
  };

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={pages.item('orchestrations')}
        // One total: jobs, workflows and pipelines alike, of the modules offered.
        badge={status === 'ready' || status === 'empty' ? t('count', { count: all.length }) : undefined}
        description={WORKSPACE_PAGE_DESCRIPTIONS['/settings/orchestrations']}
        actions={<UsersExportMenu onExport={exportShown} disabled={shown.length === 0} />}
      />
      {/* The policy the page sets, under its words, as on every page of Features and Access. */}
      {workspaceId && <WorkspacePolicyPicker workspaceId={workspaceId} row />}

      {error && items !== null && <Notice tone="error">{text(error)}</Notice>}
      <ModuleItemsStatus state={catalog} />
      {hidden > 0 && (
        <p className="text-xs text-muted-foreground" data-hidden-modules={hidden}>
          {t('hidden', { count: hidden })}{' '}
          <Link className="underline" href={`/workspace/${encodeURIComponent(workspaceId ?? '')}/settings/modules`}>
            {t('offerModule')}
          </Link>
        </p>
      )}

      {/* Until the offer is read, the modules it offers are not known: nothing to filter by. */}
      {status === 'error' ? (
        <LoadError onRetry={() => void load()}>{text(error)}</LoadError>
      ) : status === 'loading' ? (
        <Loading label={t('loading')} />
      ) : status === 'empty' ? (
        <EmptyState framed
          icon={<Workflow size={40} className="opacity-40" />}
          title={t('empty.title')}
          description={t('empty.description')}
        />
      ) : (
        <div className="space-y-4">
          <SettingsTableToolbar
            search={table.search}
            onSearchChange={table.setSearch}
            searchPlaceholder={t('search')}
            // No count above the search: the badge says how many, the pager how many are shown.
            meta={<SettingsTableClear table={table} />}
          />
          <EnableBulkBar state={catalog} selection={selection} noun={t('noun')} plural={t('plural')} />

          <div className="org-settings-users-table-wrap">
            <table className="org-settings-users-table">
              <SettingsTableHead
                table={table}
                leading={<SelectAllCell selection={selection} keys={selectable} noun={t('noun')} disabled={locked} />}
              />
              <tbody>
                {shown.length === 0 && <SettingsTableNoMatch colSpan={WORKFLOW_COLUMN_IDS.length + 1} noun={t('plural')} />}
                {table.paged.pageRows.map((item) => (
                  <tr key={workflowKey(item)} data-workflow={workflowKey(item)}>
                    <SelectRowCell
                      selection={selection}
                      rowKey={item.item ? moduleItemKey(item.item) : workflowKey(item)}
                      label={item.display_name}
                      disabled={!item.item || locked}
                    />
                    <td className="align-top">
                      <p className="font-medium">{item.display_name}</p>
                      {item.description ? (
                        <p dir="auto" className="line-clamp-2 text-xs text-muted-foreground own-direction" title={item.description}>
                          {item.description}
                        </p>
                      ) : null}
                    </td>
                    <td>
                      <Badge variant={item.type === 'pipeline' ? 'warning' : item.type === 'job' ? 'neutral' : 'primary'}>
                        {item.type}
                      </Badge>
                    </td>
                    <td className="truncate text-muted-foreground">
                      {/* Its row in Access › Modules, where the workspace offers it. */}
                      <ModuleLink workspaceId={workspaceId ?? ''} module={item.module_id} />
                    </td>
                    <EnabledCell state={catalog} item={item.item ?? null} label={item.display_name} />
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <TablePager total={shown.length} paged={table.paged} />
        </div>
      )}
    </div>
  );
}
