'use client';

import { useCallback, useEffect, useId, useMemo, useState } from 'react';
import { Lock, Users } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { useMapsStore } from '@/stores/maps';
import { LayoutApiError } from '../lib/layouts-api';
import {
  accessSummaryText,
  mapsPermissionsApi,
  type MapsAccessItem,
  type MapsItemKind,
  type MapsPermissionsResponse,
} from '../lib/permissions-api';

/** The API's errors as it sent them, else ours. */
function apiErrorText(error: unknown, fallback: Message): Text {
  if (error instanceof LayoutApiError && error.errors.length) return error.errors.join('\n');
  return error instanceof Error ? error.message : fallback;
}

/** Settings → Maps access policy for the current workspace (admins only). */
export function useMapsPermissions(workspaceId: string, enabled: boolean) {
  const text = useText();
  const [data, setData] = useState<MapsPermissionsResponse | null>(null);
  const [error, setError] = useState<Text | null>(null);

  const reload = useCallback(async () => {
    if (!enabled || !workspaceId) return;
    try {
      setData(await mapsPermissionsApi.list(workspaceId));
      setError(null);
    } catch (e) {
      setError(apiErrorText(e, msg('maps.access.loadFailed')));
    }
  }, [workspaceId, enabled]);

  useEffect(() => {
    void reload();
  }, [reload]);

  const names = useMemo(
    () => new Map((data?.workspaces ?? []).map((w) => [w.id, w.name])),
    [data?.workspaces],
  );
  const find = useCallback(
    (kind: MapsItemKind, itemId: string) =>
      data?.items.find((item) => item.kind === kind && item.item_id === itemId),
    [data],
  );

  // `error` stays a string (Settings › Maps shows it), in the page's language.
  return { data, error: error === null ? null : text(error), names, find, reload };
}

export type MapsPermissions = ReturnType<typeof useMapsPermissions>;

/** Access column cell: summary, and an editor when the user may change it. */
export function MapsAccessCell({
  workspaceId,
  kind,
  itemId,
  permissions,
}: {
  workspaceId: string;
  kind: MapsItemKind;
  itemId: string;
  permissions: MapsPermissions;
}) {
  const t = useTranslations('maps.access');
  const text = useText();
  const [open, setOpen] = useState(false);
  const item = permissions.find(kind, itemId);
  if (!item) return <span className="text-muted-foreground">—</span>;
  const summary = text(accessSummaryText(item, permissions.names));
  if (!item.editable) {
    const why = item.owner
      ? t('sharedFrom', { name: permissions.names.get(item.owner) ?? item.owner })
      : t('deploymentLocked');
    return (
      <span className="inline-flex min-w-0 items-center gap-1 text-muted-foreground" title={why}>
        <Lock size={12} className="shrink-0" aria-hidden />
        <span className="truncate">{item.owner ? why : summary}</span>
      </span>
    );
  }
  return (
    <>
      <button
        type="button"
        className="inline-flex min-w-0 max-w-full items-center gap-1 text-start underline-offset-2 hover:underline"
        onClick={() => setOpen(true)}
        title={t('chooseHint')}
      >
        <Users size={12} className="shrink-0" aria-hidden />
        <span dir="auto" className="truncate own-direction">{summary}</span>
      </button>
      {open && permissions.data ? (
        <MapsAccessModal
          workspaceId={workspaceId}
          item={item}
          data={permissions.data}
          onClose={() => setOpen(false)}
          onSaved={() => void permissions.reload()}
        />
      ) : null}
    </>
  );
}

type AccessScope = 'all' | 'some' | 'none';

function MapsAccessModal({
  workspaceId,
  item,
  data,
  onClose,
  onSaved,
}: {
  workspaceId: string;
  item: MapsAccessItem;
  data: MapsPermissionsResponse;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations('maps.access');
  const tc = useTranslations('common');
  const text = useText();
  const titleId = useId();
  const loadLayouts = useMapsStore((s) => s.loadLayouts);
  const deployment = item.owner === '';
  // Deployment items may also be available nowhere (kept, but listed in no workspace).
  const [scope, setScope] = useState<AccessScope>(() =>
    item.all_workspaces ? 'all' : deployment && item.workspace_ids.length === 0 ? 'none' : 'some',
  );
  const all = scope === 'all';
  const [selected, setSelected] = useState<Set<string>>(() => new Set(item.workspace_ids));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  // Workspaces already in the list that this user does not administer stay as they are.
  const others = item.workspace_ids.filter((id) => !data.workspaces.some((w) => w.id === id));

  const toggle = (id: string, on: boolean) =>
    setSelected((current) => {
      const next = new Set(current);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await mapsPermissionsApi.update(workspaceId, item.kind, item.item_id, {
        all_workspaces: all,
        workspace_ids: scope === 'some' ? [...selected] : [],
      });
      // The current workspace may have gained or lost the item.
      await loadLayouts(workspaceId, true);
      onSaved();
      onClose();
    } catch (e) {
      setError(apiErrorText(e, msg('maps.access.saveFailed')));
      setBusy(false);
    }
  };

  return (
    <Dialog
      size="xl"
      title={t('modalTitle', { title: item.title })}
      description={deployment ? t('deploymentDescription') : t('ownedDescription')}
      onClose={onClose}
      onSubmit={busy ? undefined : () => void save()}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            {tc('cancel')}
          </Button>
          <Button onClick={() => void save()} disabled={busy}>
            {t('save')}
          </Button>
        </>
      }
    >
      <fieldset className="space-y-2">
        <label className="flex items-center gap-2 text-sm">
          <input
            type="radio"
            name={`${titleId}-scope`}
            checked={all}
            disabled={!data.superadmin}
            onChange={() => setScope('all')}
          />
          {data.superadmin ? t('scope.all') : t('scope.allAdminsOnly')}
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="radio"
            name={`${titleId}-scope`}
            checked={scope === 'some'}
            onChange={() => setScope('some')}
          />
          {deployment ? t('scope.only') : t('scope.plus')}
        </label>
        {deployment ? (
          <label className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name={`${titleId}-scope`}
              checked={scope === 'none'}
              onChange={() => setScope('none')}
            />
            {t('scope.none')}
            <span className="text-xs text-muted-foreground">{t('scope.noneHint')}</span>
          </label>
        ) : null}
      </fieldset>
      {scope === 'some' ? (
        <div className="max-h-64 space-y-1 overflow-y-auto border border-border p-2">
          {data.workspaces.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t('noOtherWorkspaces')}</p>
          ) : null}
          {data.workspaces.map((w) => {
            const owner = w.id === item.owner;
            return (
              <label key={w.id} className="flex items-center gap-2 text-sm">
                <Checkbox
                  checked={owner || selected.has(w.id)}
                  disabled={owner}
                  onCheckedChange={(checked) => toggle(w.id, checked === true)}
                  aria-label={w.name}
                />
                <span dir="auto" className="truncate own-direction">{w.name}</span>
                {owner ? <span className="text-xs text-muted-foreground">{t('ownerTag')}</span> : null}
                {w.id === workspaceId && !owner ? (
                  <span className="text-xs text-muted-foreground">{t('thisWorkspaceTag')}</span>
                ) : null}
              </label>
            );
          })}
          {others.length > 0 ? (
            <p className="pt-1 text-xs text-muted-foreground">
              {t('alsoKept', { count: others.length })}
            </p>
          ) : null}
        </div>
      ) : null}
      {error ? <p className="maps-form-field__error whitespace-pre-line">{text(error)}</p> : null}
    </Dialog>
  );
}
