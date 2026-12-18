'use client';

/**
 * Features › Agents, Apps and Orchestrations of an organization (`org:<id>`, "<O> access") and of
 * the platform (an organization's access, or "Default organization access" for new
 * organizations), #1982: the level's Access › Modules on the page's kinds, laid out as a
 * workspace's pages (a search, columns that sort and filter, 20 rows a page, an export), each
 * switch one save of the same policy Modules edits. The items are the modules' alone
 * (`useModuleItems`): an organization's owners and admins see what its access allows (the API's
 * ceiling), the platform admin every item. A workspace's own agents are its own page's.
 */
import { useMemo, type ReactNode } from 'react';
import Link from 'next/link';
import { Bot, LayoutGrid, Network, type LucideIcon } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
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
import { SelectAllCell, SelectRowCell, useRowSelection } from '@/components/settings/bulk-access';
import { EnableBulkBar, EnabledCell, ModuleItemsStatus } from '@/components/settings/module-items';
import { moduleItemKey } from '@/components/settings/module-items-model';
import { useModuleItems } from '@/components/settings/use-module-items';
import { isNewOrganizationsTarget } from '@/lib/access-model/target';
import type { OfferApi } from '@/lib/access-model/workspace-offer';
import type { IamAdminApi } from '@/lib/iam-admin/api';
import {
  MODULE_ITEMS_PAGES,
  MODULE_ITEM_EXPORT_HEADERS,
  itemType,
  moduleItemCellValues,
  moduleItemColumns,
  moduleItemExportRow,
  moduleItemSearchTexts,
  sortedModuleItems,
  type ModuleItemsPageId,
} from './module-items-page-model';

/** A workspace's icons (`components/shell/settings-nav.tsx`). */
const PAGE_ICONS: Record<ModuleItemsPageId, LucideIcon> = { agents: Bot, apps: LayoutGrid, orchestrations: Network };

const TYPE_BADGE: Record<string, 'primary' | 'warning' | 'neutral'> = { pipeline: 'warning', job: 'neutral' };

export function ModuleItemsPage({
  page,
  target,
  description,
  modulesHref,
  pickerPrefix,
  offerApi,
  iamApi,
}: {
  page: ModuleItemsPageId;
  /** `org:<id>` or `new-organizations` (`lib/access-model/target`). */
  target: string;
  /** Under the title; a new organization's page says its own. */
  description: string;
  /** A module's row in the level's Access › Modules. */
  modulesHref: (module: string) => string;
  /** Platform settings: the Organization picker (an organization, or New organizations). */
  pickerPrefix?: ReactNode;
  offerApi?: OfferApi;
  iamApi?: IamAdminApi;
}) {
  const spec = MODULE_ITEMS_PAGES[page];
  const Icon = PAGE_ICONS[page];
  const catalog = useModuleItems({
    workspaceId: target,
    kinds: spec.kinds,
    // Undefined: the hook's own clients.
    offerApi,
    iamApi,
  });
  const columns = useMemo(() => moduleItemColumns(spec), [spec]);
  const rows = useMemo(() => sortedModuleItems(catalog.items), [catalog.items]);
  const table = useSettingsTable({
    rows,
    columns,
    cellValues: moduleItemCellValues,
    searchTexts: moduleItemSearchTexts,
    initialSort: 'module',
  });
  const shown = table.shown;
  const selectable = useMemo(() => shown.map(moduleItemKey), [shown]);
  const selection = useRowSelection(selectable);
  const locked = !catalog.editable || catalog.saving;
  const newOrganizations = isNewOrganizationsTarget(target);

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    downloadTableExport(MODULE_ITEM_EXPORT_HEADERS, shown.map(moduleItemExportRow), format, `${page}_${date}`, spec.title);
  };

  return (
    <div className="space-y-6" data-module-items-page={page}>
      <SettingsPageHeader
        title={spec.title}
        badge={catalog.ready ? `${rows.length} ${rows.length === 1 ? spec.noun : spec.plural}` : undefined}
        description={
          newOrganizations
            ? `The ${spec.plural} a new organization starts offering its workspaces (a copy, made once)`
            : description
        }
        actions={<UsersExportMenu onExport={exportShown} disabled={shown.length === 0} />}
      />
      {pickerPrefix ? (
        <div className="-mt-3 flex flex-wrap items-center justify-start gap-4" data-policy-picker="">
          {pickerPrefix}
        </div>
      ) : null}

      <ModuleItemsStatus state={catalog} />

      {!catalog.ready ? (
        <Loading label={`Loading ${spec.plural}…`} />
      ) : rows.length === 0 ? (
        <EmptyState
          framed
          icon={<Icon size={40} className="opacity-40" />}
          title={`No ${spec.plural}`}
          description={`No module listed in Access › Modules brings ${spec.plural} here.`}
        />
      ) : (
        <div className="space-y-4">
          <SettingsTableToolbar
            search={table.search}
            onSearchChange={table.setSearch}
            searchPlaceholder={`Search ${spec.plural}...`}
            // No count above the search: the badge says how many, the pager how many are shown.
            meta={<SettingsTableClear table={table} />}
          />
          <EnableBulkBar state={catalog} selection={selection} noun={spec.noun} plural={spec.plural} />

          <div className="org-settings-users-table-wrap">
            <table className="org-settings-users-table">
              <SettingsTableHead
                table={table}
                leading={
                  <SelectAllCell
                    selection={selection}
                    keys={selectable}
                    noun={spec.noun}
                    disabled={locked}
                  />
                }
              />
              <tbody>
                {shown.length === 0 && <SettingsTableNoMatch colSpan={columns.length + 1} noun={spec.plural} />}
                {table.paged.pageRows.map((item) => {
                  const key = moduleItemKey(item);
                  const type = itemType(item.kind);
                  return (
                    <tr key={key} data-module-item={key}>
                      <SelectRowCell selection={selection} rowKey={key} label={item.label} disabled={locked} />
                      <td className="align-top">
                        <p className="font-medium">{item.label}</p>
                        {item.label !== item.name ? (
                          <p className="text-xs text-muted-foreground">{item.name}</p>
                        ) : null}
                      </td>
                      {spec.kinds.length > 1 ? (
                        <td>
                          <Badge variant={TYPE_BADGE[type] ?? 'primary'}>{type}</Badge>
                        </td>
                      ) : null}
                      <td className="truncate text-muted-foreground">
                        {/* Its row in Access › Modules, where the level offers it whole or item by item. */}
                        <Link
                          href={modulesHref(item.module)}
                          data-module-link=""
                          title={`What this policy allows of ${item.module}: Access › Modules`}
                          className="hover:text-primary hover:underline"
                        >
                          {item.module}
                        </Link>
                      </td>
                      <EnabledCell state={catalog} item={item} label={item.label} />
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <TablePager total={shown.length} paged={table.paged} />
        </div>
      )}
    </div>
  );
}
