'use client';

import { Ltr } from '@/components/ui/ltr';
import { StatusLine } from '@/components/ui/status-line';
import Link from 'next/link';
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { AlertCircle } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { translate, UserError, msg, useText, type Message, type Text } from '@/i18n/message';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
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
  ONTOLOGY_COLUMN_SPECS,
  ONTOLOGY_EXPORT_COLUMNS,
  ontologyBulkChanges,
  ontologyCellValues,
  ontologyExportRow,
  ontologyNote,
  ontologyOpens,
  ontologySearchTexts,
} from './ontologies-offer-model';

const DEFAULT_API = createOfferApi();

function message(error: unknown, fallback: Message): Text {
  return error instanceof UserError ? translate(error.text) : error instanceof Error && error.message ? error.message : fallback;
}


/**
 * Features › Ontologies above a workspace (#1913): the ontology files the workspaces of an
 * organization may offer ("<O> access", Organization settings, and Platform settings with the
 * organization picked atop) or what a new organization starts offering (Platform settings): every file
 * (the ones added later too) or those named, laid out as a workspace's Ontologies. A table of
 * switches: each change is saved at once, and said; the files selected change together. One a
 * policy above closes shows closed.
 */
export function OntologiesOffer({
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
  const t = useTranslations('settings.workspace.ontologies');
  const text = useText();
  const pages = useWorkspaceSettingsText();
  /** The batch actions: offer the files selected, or take them back. */
  const bulkActions = useMemo(
    () => onOffActions({ on: t('bulk.offer'), off: t('bulk.takeBack') }, (on) => (on ? t('bulk.onDetail') : t('bulk.offDetail'))),
    [t]
  );
  const [state, setState] = useState<OfferState | null>(null);
  const [error, setError] = useState<Text>('');
  const [notice, setNotice] = useState<Text>('');
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      setState(await api.read(target));
      setError('');
    } catch (e) {
      setError(message(e, msg('settings.workspace.ontologies.errors.read')));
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
  const columns = useMemo(
    () => ONTOLOGY_COLUMN_SPECS.map((column) => ({ ...column, label: t(`columns.${column.id}`) })),
    [t]
  );
  const table = useSettingsTable({
    rows,
    columns,
    cellValues: (row, column) => ontologyCellValues(row, column, text),
    searchTexts: (row) => ontologySearchTexts(row, text),
    initialSort: 'name',
  });
  const shown = table.shown;
  const access = state?.policy ?? state?.access_policy ?? null;
  const accessHref = access ? ownerHref(access.owner_scope, access.id) : null;
  const selection = useRowSelection(useMemo(() => shown.map((row) => row.id), [shown]));
  const offeredCount = rows.filter((row) => row.offered).length;

  /** One write of the offer for `changes`, then what it did said in `done`. */
  const save = async (changes: Record<string, boolean>, done: Text) => {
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
      setError(message(e, msg('settings.workspace.ontologies.errors.save')));
    } finally {
      setSaving(false);
    }
  };

  const toggle = (row: OntologyRow, on: boolean) =>
    void save({ [row.id]: on }, msg('settings.workspace.ontologies.saved', { name: row.label, on: String(on) }));

  const applyBulk = async (id: string) => {
    const on = id === 'on';
    const changes = ontologyBulkChanges(rows, selection.selected, on);
    const count = Object.keys(changes).length;
    await save(changes, msg('settings.workspace.ontologies.bulkSaved', { count, on: String(on) }));
  };
  const skipped = () => rows.filter((row) => selection.selected.has(row.id) && !row.editable).length;

  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    const headers = ONTOLOGY_EXPORT_COLUMNS.map((id) => t(`columns.${id}`));
    downloadTableExport(
      headers,
      shown.map((row) => ontologyExportRow(row, text)),
      format,
      `ontologies_${date}`,
      pages.item('ontologies')
    );
  };

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={pages.item('ontologies')}
        badge={
          part
            ? part.every
              ? t('badgeEvery', { count: rows.length })
              : t('badgeSome', { offered: offeredCount, count: rows.length })
            : undefined
        }
        description={
          <>
            {t.rich('description', {
              target: newOrganizations ? 'newOrganizations' : 'organization',
              access: accessHref && access ? 'yes' : 'no',
              name: access?.name ?? '',
              every: part?.every ? 'yes' : 'no',
              link: (chunks) => (accessHref ? <Link href={accessHref}>{chunks}</Link> : chunks),
            })}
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
          {text(error)}
        </Notice>
      )}
      {part?.error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {part.error}
        </Notice>
      )}
      {state && !state.editable && (
        <Notice>{access ? t('readOnly', { name: access.name }) : t('noAccessPolicy')}</Notice>
      )}
      <StatusLine marker="ontologies-notice">{text(notice)}</StatusLine>

      {!state ? (
        !error && <Loading label={t('loading')} />
      ) : !part || (rows.length === 0 && !part.error) ? (
        <EmptyState framed title={t('empty')} />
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
                    keys={shown.filter((row) => row.editable).map((row) => row.id)}
                    noun={t('noun')}
                    disabled={saving}
                  />
                }
              />
              <tbody>
                {shown.length === 0 && <SettingsTableNoMatch colSpan={ONTOLOGY_COLUMN_SPECS.length + 1} noun={t('plural')} />}
                {table.paged.pageRows.map((row) => {
                  const note = ontologyNote(row);
                  return (
                    <tr key={row.id} data-ontology={row.id} className="align-top">
                      <SelectRowCell selection={selection} rowKey={row.id} label={row.label} disabled={saving || !row.editable} />
                      <td>
                        <span className="font-medium text-foreground">{row.label}</span>
                        <p className="font-mono text-xs text-muted-foreground"><Ltr>{row.id}</Ltr></p>
                      </td>
                      <td className="text-muted-foreground">{row.module ?? ''}</td>
                      <td>
                        <Checkbox
                          checked={row.offered}
                          disabled={saving || (row.offered ? !row.editable : !ontologyOpens(row))}
                          aria-label={t('offerItem', { name: row.label })}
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
