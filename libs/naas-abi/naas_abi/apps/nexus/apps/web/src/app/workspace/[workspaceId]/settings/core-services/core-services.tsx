'use client';

import { StatusLine } from '@/components/ui/status-line';
import Link from 'next/link';
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { AlertCircle } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { UserError, msg, useText, type Message, type Text } from '@/i18n/message';
import { ownerHref } from '@/components/access/policies/policy-owners';
import { ActionEmitsChips, EmitsNote, useActionEmits } from '@/components/activity/action-emits-ui';
import type { ActionEmitsApi } from '@/components/activity/action-emits';
import { AccessLevelChoice } from '@/components/settings/access-level-choice';
import { BulkAccessBar, SelectAllCell, SelectRowCell, useRowSelection } from '@/components/settings/bulk-access';
import { PolicyPicker } from '@/components/settings/policy-picker';
import { UnnarrowedNotice } from '@/components/settings/unnarrowed-notice';
import { isOrgTarget, listsEveryItem } from '@/lib/access-model/target';
import { isAllowList } from '@/lib/access-model/workspace-offer';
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
import {
  createAccessLevelsApi,
  useLevelLabel,
  type AccessLevel,
  type AccessLevelsApi,
  type LevelRow,
  type LevelsState,
  withinCeiling,
} from '@/lib/access-model/access-levels';
import {
  SERVICE_COLUMN_IDS,
  SERVICE_EXPORT_COLUMNS,
  serviceCellValues,
  serviceExportRow,
  serviceSearchTexts,
} from './core-services-model';

const DEFAULT_API = createAccessLevelsApi();

const message = (e: unknown, fallback: Message): Text => (e instanceof UserError ? e.text : e instanceof Error && e.message ? e.message : fallback);

/**
 * Settings › Access › Services: how far people go with each core service of the engine (the
 * triple store's graphs, object storage, vector store, datasets, documents, secrets...) in the
 * workspace, apart from the Nexus features (Access › Features). A policy picked in the header:
 * "<W> access" caps it for everyone in the workspace, admins included (Denies above the level);
 * another policy grants it to its holders (Allows up to the level). Each change is saved at once,
 * as the caller. An access policy in an older form (`allow_list` false) narrows nothing: its levels
 * read as they are and none is set (the API says it not editable). For a platform administrator,
 * each action unfolded shows the event types it emits, each a link to
 * Activity (#1869).
 */
export function CoreServices({
  workspaceId,
  api = DEFAULT_API,
  initialPolicy = null,
  onPolicyChange,
  pickerPrefix,
  emitsApi,
}: {
  workspaceId: string;
  api?: AccessLevelsApi;
  /** What each action emits (`GET /api/admin/events/emits`); null reads nothing. Left out:
   *  read for a platform administrator. */
  emitsApi?: ActionEmitsApi | null;
  initialPolicy?: string | null;
  onPolicyChange?: (policyId: string | null) => void;
  /** Before the Policy dropdown, in its row: Platform settings' Organization picker. */
  pickerPrefix?: ReactNode;
}) {
  const t = useTranslations('settings.workspace.coreServices');
  const tc = useTranslations('common');
  const text = useText();
  const levelLabel = useLevelLabel();
  const [policyId, setPolicyId] = useState<string | null>(initialPolicy);
  const [state, setState] = useState<LevelsState | null>(null);
  const [error, setError] = useState<Text>('');
  const [notice, setNotice] = useState<Text>('');
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      setState(await api.read(workspaceId, 'service', policyId));
      setError('');
    } catch (e) {
      setError(message(e, msg('settings.workspace.coreServices.errors.read')));
    }
  }, [api, workspaceId, policyId]);

  useEffect(() => {
    setState(null);
    setNotice('');
    void load();
  }, [load]);

  // A workspace offers no level above its organization's cap (#1690); an organization's admins
  // none above what "<O> access" caps (the API's ceiling; none for the platform admin).
  const rows = useMemo(
    () => (listsEveryItem(workspaceId) ? (state?.rows ?? []) : (state?.rows ?? []).map(withinCeiling)),
    [state, workspaceId],
  );
  // One read for the page: the services' actions and what they emit.
  const emits = useActionEmits(useMemo(() => rows.map((row) => row.name), [rows]), emitsApi);
  const columns = useMemo(
    () => SERVICE_COLUMN_IDS.map((id) => ({ id, label: t(`columns.${id}`) })),
    [t]
  );
  const table = useSettingsTable({
    rows,
    columns,
    cellValues: (row, column) => serviceCellValues(row, column, levelLabel),
    searchTexts: (row) => serviceSearchTexts(row, levelLabel),
    initialSort: 'service',
  });

  // Rows checked for a batch change of access (the rows shown: select all takes them).
  const selection = useRowSelection(useMemo(() => table.shown.map((row) => row.key), [table.shown]));
  /** The selected rows `level` fits (a service has the levels its actions have). */
  const bulkRows = (level: AccessLevel) =>
    rows.filter((row) => selection.selected.has(row.key) && row.choices.includes(level));

  /** Every selected row `level` fits, in one save. */
  const applyBulk = async (level: AccessLevel) => {
    const changes = Object.fromEntries(bulkRows(level).filter((row) => row.level !== level).map((row) => [row.key, level]));
    if (Object.keys(changes).length === 0 || !isAllowList(state)) return;
    setSaving(true);
    setNotice('');
    try {
      const next = await api.save(workspaceId, 'service', changes, policyId);
      setState(next);
      setError('');
      const n = Object.keys(changes).length;
      setNotice(t('bulkSaved', { count: n, level: levelLabel(level) }));
    } catch (e) {
      setError(message(e, msg('settings.workspace.coreServices.errors.save')));
    } finally {
      setSaving(false);
    }
  };

  const change = async (row: LevelRow, level: AccessLevel) => {
    if (!isAllowList(state)) return;
    setSaving(true);
    setNotice('');
    try {
      const next = await api.save(workspaceId, 'service', { [row.key]: level }, policyId);
      setState(next);
      setError('');
      setNotice(t('saved', { label: row.label, level: levelLabel(level) }));
    } catch (e) {
      setError(message(e, msg('settings.workspace.coreServices.errors.save')));
    } finally {
      setSaving(false);
    }
  };

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    const headers = SERVICE_EXPORT_COLUMNS.map((id) =>
      id === 'name' ? tc('name') : id === 'service' || id === 'access' ? t(`columns.${id}`) : levelLabel(id)
    );
    downloadTableExport(
      headers,
      table.shown.map((row) => serviceExportRow(row, levelLabel)),
      format,
      `services_${date}`,
      t('exportSheet')
    );
  };

  const access = state?.access_policy ?? null;
  const edited = state?.policy ?? access;
  const allowList = isAllowList(state);
  const editable = (state?.editable ?? false) && allowList;
  const editedHref = edited ? ownerHref(edited.owner_scope, edited.id) : null;
  const cap = state?.mode !== 'grant';
  const pick = (id: string) => {
    const next = access && id === access.id ? null : id;
    setPolicyId(next);
    onPolicyChange?.(next);
  };

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={t('title')}
        badge={state ? t('count', { count: rows.length }) : undefined}
        description={
          cap && isOrgTarget(workspaceId) ? (
            t('descriptionOrganization')
          ) : cap ? (
            t('descriptionWorkspace')
          ) : (
            <>
              {t.rich('descriptionGrant', {
                name: edited?.name ?? '',
                access: access ? 'yes' : 'no',
                accessName: access?.name ?? '',
                link: (chunks) => (editedHref && edited ? <Link href={editedHref}>{chunks}</Link> : chunks),
              })}
            </>
          )
        }
        actions={
          <>
            <UsersExportMenu onExport={exportShown} disabled={table.shown.length === 0} />
          </>
        }
      />

      {/* The policy edited, under the page's words, at its left. */}
      <div className="-mt-3 flex flex-wrap items-center justify-start gap-4" data-policy-picker="">
        {pickerPrefix}
        <PolicyPicker policies={state?.policies} current={edited} value={edited?.id} onChange={pick} disabled={saving} />
      </div>

      {error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {text(error)}
        </Notice>
      )}
      <StatusLine marker="services-notice">{text(notice)}</StatusLine>
      {state && !allowList ? (
        <UnnarrowedNotice policy={edited?.name} />
      ) : (
        state && !state.editable && state.reason && <Notice tone="info">{state.reason}</Notice>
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
            searchPlaceholder={t('search')}
            meta={<SettingsTableClear table={table} />}
          />
          {allowList ? (
            <BulkAccessBar
              selection={selection}
              noun={t('noun')}
              plural={t('plural')}
              levels={['none', 'read', 'write', 'admin']}
              onApply={applyBulk}
              skippedFor={(level) => selection.selected.size - bulkRows(level).length}
              disabled={saving || !editable}
            />
          ) : null}
          <div className="org-settings-users-table-wrap">
            <table className="org-settings-users-table">
              <SettingsTableHead
                table={table}
                leading={
                  <SelectAllCell
                    selection={selection}
                    keys={table.shown.map((row) => row.key)}
                    noun={t('noun')}
                    disabled={saving || !editable}
                  />
                }
              />
              <tbody>
                {table.shown.length === 0 && <SettingsTableNoMatch colSpan={SERVICE_COLUMN_IDS.length + 1} noun={t('plural')} />}
                {table.paged.pageRows.map((row) => (
                  <tr key={row.key} data-service={row.name} className="align-top">
                    <SelectRowCell selection={selection} rowKey={row.key} label={row.label} disabled={saving || !editable} />
                    <td>
                      <p className="font-medium text-foreground">{row.label}</p>
                      <p className="text-xs text-muted-foreground">{row.name}</p>
                    </td>
                    <td data-field="access">
                      <AccessLevelChoice
                        row={row}
                        value={row.level}
                        mode={state.mode}
                        disabled={!editable || saving}
                        emits={emits ? (action) => <ActionEmitsChips action={action} index={emits} /> : undefined}
                        emitsNote={<EmitsNote />}
                        onChange={(level) => void change(row, level)}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      <TablePager total={table.shown.length} paged={table.paged} />
    </div>
  );
}
