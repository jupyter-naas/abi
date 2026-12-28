'use client';

import { useMemo, useState } from 'react';
import { Loader2, Pencil, Plus, RotateCcw, Trash2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { useConfirm } from '@/components/ui/dialogs';
import { Ltr } from '@/components/ui/ltr';
import { settingsTable } from '@/components/settings/settings-ui';
import { cn } from '@/lib/utils';
import { useMapsStore, workspaceLayoutsOf } from '@/stores/maps';
import { basemapsApi, type BasemapCategory, type WorkspaceBasemap } from '../lib/basemaps-api';
import { LayoutApiError } from '../lib/layouts-api';
import { basemapDefFromApi } from '../lib/maps-basemaps';
import { MapsBasemapThumb } from './maps-basemap-control';
import { MapsNewBasemapModal } from './maps-new-basemap-modal';
import { MapsAccessCell, type MapsPermissions } from './maps-settings-access';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';

const CATEGORIES: readonly BasemapCategory[] = ['standard', 'organization', 'custom'];
const RENDERERS = ['tile', 'countries', 'geojson'] as const;

/** The API's errors as it sent them, else ours. */
function apiErrorText(error: unknown, fallback: Message): Text {
  if (error instanceof LayoutApiError && error.errors.length) return error.errors.join('\n');
  return error instanceof Error ? error.message : fallback;
}

/**
 * Settings → Maps basemaps: the workspace catalog from `/api/maps/basemaps`.
 * Seeded basemaps can be edited and hidden; custom ones can also be deleted.
 * One shown basemap can be the workspace default: the map opens on it for every
 * member who has not picked one in this workspace. Changes save at once, like
 * the Enabled checkboxes.
 */
export function MapsSettingsBasemapsSection({
  workspaceId,
  canEdit,
  permissions,
}: {
  workspaceId: string;
  canEdit: boolean;
  permissions?: MapsPermissions;
}) {
  const t = useTranslations('maps.basemapsSettings');
  const tc = useTranslations('common');
  const text = useText();
  const showAccess = canEdit && permissions !== undefined;
  const catalog = useMapsStore((s) => workspaceLayoutsOf(s, workspaceId));
  const applyLayouts = useMapsStore((s) => s.applyLayouts);
  const loadLayouts = useMapsStore((s) => s.loadLayouts);
  const { confirm, dialog: confirmDialog } = useConfirm();
  const [editing, setEditing] = useState<WorkspaceBasemap | null>(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<Text | null>(null);

  const rows = catalog.basemaps;
  const hidden = useMemo(() => new Set(catalog.hiddenBasemaps), [catalog.hiddenBasemaps]);
  const shownCount = rows.filter((row) => !hidden.has(row.id)).length;
  const takenIds = useMemo(() => new Set(rows.map((row) => row.id)), [rows]);
  const defaultId = catalog.defaultBasemapId;
  const storedDefault = catalog.workspaceDefaultBasemapId;
  const storedDefaultRow = rows.find((row) => row.id === storedDefault);
  const defaultTitle = rows.find((row) => row.id === defaultId)?.title ?? defaultId;
  // Set, but its basemap is hidden or gone: the deployment default applies.
  const storedDefaultIdle = storedDefault !== null && storedDefault !== defaultId;

  const setDefault = async (id: string | null) => {
    setBusyId(id ?? 'default');
    setError(null);
    try {
      const result = await basemapsApi.setDefault(workspaceId, id);
      applyLayouts(workspaceId, {
        defaultBasemapId: result.default_basemap_id,
        workspaceDefaultBasemapId: result.workspace_default_basemap_id,
      });
    } catch (e) {
      setError(apiErrorText(e, msg('maps.basemapsSettings.defaultFailed')));
    } finally {
      setBusyId(null);
    }
  };

  const toggleShown = async (row: WorkspaceBasemap) => {
    setBusyId(row.id);
    setError(null);
    try {
      const result = await basemapsApi.setHidden(workspaceId, row.id, !hidden.has(row.id));
      applyLayouts(workspaceId, { hiddenBasemaps: result.hidden });
      // Hiding or showing the workspace default changes which basemap maps open on.
      if (row.id === storedDefault) await loadLayouts(workspaceId, true);
    } catch (e) {
      setError(apiErrorText(e, msg('maps.basemapsSettings.toggleFailed')));
    } finally {
      setBusyId(null);
    }
  };

  const remove = async (row: WorkspaceBasemap) => {
    const ok = await confirm({
      title: t('deleteTitle', { title: row.title }),
      description: t('deleteDescription'),
      confirmLabel: tc('delete'),
      destructive: true,
    });
    if (!ok) return;
    setBusyId(row.id);
    setError(null);
    try {
      await basemapsApi.remove(workspaceId, row.id);
      await loadLayouts(workspaceId, true);
    } catch (e) {
      setError(apiErrorText(e, msg('maps.basemapsSettings.deleteFailed')));
    } finally {
      setBusyId(null);
    }
  };

  const openEditor = (row: WorkspaceBasemap | null) => {
    setEditing(row);
    setModalOpen(true);
  };

  return (
    <>
      {confirmDialog}
      <Card
        title={t('title')}
        description={t('description')}
        actions={
          canEdit ? (
            <Button variant="secondary" onClick={() => openEditor(null)}>
              <Plus size={16} /> {t('new')}
            </Button>
          ) : undefined
        }
      >
        {!canEdit ? (
          <Notice>{t('adminOnly')}</Notice>
        ) : null}
        {error ? (
          <Notice tone="error">
            <span role="alert" className="whitespace-pre-line">{text(error)}</span>
          </Notice>
        ) : null}

        <p className="mb-3 text-sm text-muted-foreground">
          {shownCount === rows.length
            ? t('shownAll', { total: rows.length })
            : t('shownSome', { shown: shownCount, total: rows.length })}
        </p>

        <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-sm">
          <span className="text-muted-foreground">
            {t.rich('opensOn', {
              title: defaultTitle,
              source: storedDefault !== null && !storedDefaultIdle ? 'workspace' : 'deployment',
              strong: (chunks) => <span className="font-medium text-foreground">{chunks}</span>,
            })}
            {storedDefaultIdle
              ? ` ${t('defaultIdle', { title: storedDefaultRow?.title ?? storedDefault })}`
              : ''}
          </span>
          {canEdit && storedDefault !== null ? (
            <Button
              variant="secondary"
              size="sm"
              disabled={busyId !== null}
              onClick={() => void setDefault(null)}
              title={t('resetHint')}
            >
              {busyId === 'default' ? <Loader2 size={14} className="animate-spin" /> : <RotateCcw size={14} />}
              {t('reset')}
            </Button>
          ) : null}
        </div>

        <div className="overflow-x-hidden border border-border bg-card">
          <table className={cn(settingsTable.table, 'table-fixed')}>
            <thead>
              <tr className={settingsTable.headRow}>
                <th className={settingsTable.th}>{tc('name')}</th>
                <th className={cn(settingsTable.th, 'w-32')}>{t('columns.column')}</th>
                <th className={cn(settingsTable.th, 'w-28')}>{t('columns.style')}</th>
                {showAccess ? <th className={cn(settingsTable.th, 'w-44')}>{t('columns.access')}</th> : null}
                <th className={cn(settingsTable.th, 'w-24')}>{tc('enabled')}</th>
                <th className={cn(settingsTable.th, 'w-32')}>{t('columns.default')}</th>
                <th className={cn(settingsTable.th, 'w-24')} aria-label={tc('actions')} />
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={showAccess ? 7 : 6} className={cn(settingsTable.td, 'text-muted-foreground')}>
                    <Loader2 size={14} className="me-2 inline animate-spin" />
                    {tc('loading')}
                  </td>
                </tr>
              ) : null}
              {rows.map((row) => {
                const shown = !hidden.has(row.id);
                const busy = busyId === row.id;
                return (
                  <tr key={row.id} className={settingsTable.row}>
                    <td className={cn(settingsTable.td, 'max-w-0')}>
                      <div className="flex min-w-0 items-center gap-3">
                        <div className="h-9 w-9 shrink-0 overflow-hidden border border-border bg-muted">
                          <MapsBasemapThumb workspaceId={workspaceId} def={basemapDefFromApi(row)} size={36} />
                        </div>
                        <div className="min-w-0 flex-1">
                          <div
                            className={cn('truncate font-medium', !shown && 'text-muted-foreground')}
                            title={row.title}
                          >
                            {row.title}
                          </div>
                          <div className="truncate font-mono text-xs text-muted-foreground" title={row.id}>
                            <Ltr>{row.id}</Ltr>
                            {row.system ? ` · ${t('seeded')}` : ''}
                            {row.shared_from ? ` · ${t('shared')}` : ''}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className={cn(settingsTable.td, 'truncate text-muted-foreground')}>
                      {CATEGORIES.includes(row.category) ? t(`category.${row.category}`) : row.category}
                    </td>
                    <td className={cn(settingsTable.td, 'truncate text-muted-foreground')}>
                      {(RENDERERS as readonly string[]).includes(row.renderer.kind)
                        ? t(`renderer.${row.renderer.kind as (typeof RENDERERS)[number]}`)
                        : row.renderer.kind}
                    </td>
                    {showAccess && permissions ? (
                      <td className={cn(settingsTable.td, 'max-w-0 text-xs')}>
                        <MapsAccessCell
                          workspaceId={workspaceId}
                          kind="basemap"
                          itemId={row.id}
                          permissions={permissions}
                        />
                      </td>
                    ) : null}
                    <td className={settingsTable.td}>
                      <span className="inline-flex items-center gap-2">
                        <Checkbox
                          checked={shown}
                          disabled={!canEdit || busy}
                          onCheckedChange={() => void toggleShown(row)}
                          aria-label={t('enabledLabel', { title: row.title })}
                        />
                        {busy ? <Loader2 size={12} className="animate-spin text-muted-foreground" /> : null}
                      </span>
                    </td>
                    <td className={settingsTable.td}>
                      {row.id === defaultId ? (
                        <Badge
                          variant="primary"
                          title={storedDefault === defaultId ? t('workspaceDefault') : t('deploymentDefault')}
                        >
                          {t('columns.default')}
                        </Badge>
                      ) : canEdit && shown ? (
                        <Button
                          variant="ghost"
                          size="sm"
                          disabled={busyId !== null}
                          onClick={() => void setDefault(row.id)}
                          aria-label={t('makeDefaultLabel', { title: row.title })}
                        >
                          {t('makeDefault')}
                        </Button>
                      ) : null}
                    </td>
                    <td className={settingsTable.td}>
                      {canEdit && !row.shared_from ? (
                        <span className="inline-flex items-center gap-1">
                          <Button
                            variant="ghost"
                            size="icon"
                            onClick={() => openEditor(row)}
                            aria-label={t('editLabel', { title: row.title })}
                            title={tc('edit')}
                          >
                            <Pencil size={14} />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            disabled={busy || row.system}
                            onClick={() => void remove(row)}
                            aria-label={t('deleteLabel', { title: row.title })}
                            title={row.system ? t('systemNoDelete') : tc('delete')}
                          >
                            <Trash2 size={14} />
                          </Button>
                        </span>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      <MapsNewBasemapModal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        workspaceId={workspaceId}
        takenIds={takenIds}
        basemap={editing}
      />
    </>
  );
}
