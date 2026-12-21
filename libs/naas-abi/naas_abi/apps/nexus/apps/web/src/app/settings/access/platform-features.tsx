'use client';

/**
 * Platform settings › Access › Features, the platform picked: "Platform access", what the platform
 * offers every organization. Every known feature is listed, offered or not; an organization's
 * Features lists those offered, and a feature not offered is usable nowhere. A table of switches,
 * as the other Access pages: each change is saved at once, and said; the features selected change
 * together, asked first. New organizations picked (`new-organizations`): the same table on "Default
 * organization access", the features a new organization starts offering (a copy, made once).
 */
import { StatusLine } from '@/components/ui/status-line';
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { AlertCircle } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Checkbox } from '@/components/ui/checkbox';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { Notice } from '@/components/ui/notice';
import { BulkBar, SelectAllCell, SelectRowCell, onOffActions, useRowSelection } from '@/components/settings/bulk-access';
import { SettingsPageHeader, SettingsTableToolbar } from '@/components/settings/settings-ui';
import {
  SettingsTableClear,
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import { NEW_ORGANIZATIONS_TARGET, PLATFORM_TARGET } from '@/lib/access-model/target';
import { platformFeaturePage } from '../features/features-paths';
import {
  createFeatureAccessApi,
  type FeatureAccessApi,
} from '@/app/workspace/[workspaceId]/settings/features/feature-access-api';
import {
  type FeatureAccessState,
  type FeatureRow,
} from '@/app/workspace/[workspaceId]/settings/features/feature-access-model';
import { useFeatureDescription } from '@/app/workspace/[workspaceId]/settings/features/feature-access';
import '@/app/organizations/[orgId]/settings/users/users.css';

const DEFAULT_API = createFeatureAccessApi();

type ColumnId = 'feature' | 'description' | 'offered';
const COLUMN_IDS: ColumnId[] = ['feature', 'description', 'offered'];

/** What the page says, by target: the platform's offer (`platform`), or the one new organizations copy. */
const WORDING_KEYS = { [PLATFORM_TARGET]: 'platform', [NEW_ORGANIZATIONS_TARGET]: 'newOrganizations' } as const;

type FeaturesTarget = keyof typeof WORDING_KEYS;

function message(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

export function PlatformFeatures({
  api = DEFAULT_API,
  pickerPrefix,
  target = PLATFORM_TARGET,
}: {
  api?: FeatureAccessApi;
  pickerPrefix?: ReactNode;
  target?: FeaturesTarget;
}) {
  const featureDescription = useFeatureDescription();
  const t = useTranslations('settings.platform.access.features');
  const tc = useTranslations('common');
  const wordingKey = WORDING_KEYS[target];
  const wording = useMemo(
    () => ({
      description: t(`${wordingKey}.description`),
      readFailed: t(`${wordingKey}.readFailed`),
      actions: onOffActions({ on: t('offer'), off: t('takeBack') }, (on) =>
        on ? t(`${wordingKey}.offerDetail`) : t(`${wordingKey}.takeBackDetail`)
      ),
    }),
    [t, wordingKey]
  );
  const columns = useMemo(() => COLUMN_IDS.map((id) => ({ id, label: t(`columns.${id}`) })), [t]);
  const offeredLabel = useCallback(
    (row: FeatureRow) => (row.choice === 'everyone' ? t('offered') : t('notOffered')),
    [t]
  );
  const [state, setState] = useState<FeatureAccessState | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      setState(await api.read(target));
      setError('');
    } catch (e) {
      setError(message(e, wording.readFailed));
    }
  }, [api, target, wording]);

  useEffect(() => {
    void load();
  }, [load]);

  const rows = useMemo(() => state?.features ?? [], [state]);
  const table = useSettingsTable({
    rows,
    columns,
    cellValues: (row: FeatureRow, column: ColumnId) =>
      column === 'feature' ? [row.label] : column === 'description' ? [featureDescription(row.key)] : [offeredLabel(row)],
    searchTexts: (row: FeatureRow) => [row.label, row.key, featureDescription(row.key), offeredLabel(row)],
    initialSort: 'feature',
  });
  const selection = useRowSelection(useMemo(() => table.shown.map((row) => row.key), [table.shown]));

  /** One write of the policy edited for `on`/`off` of `keys`, then what it did said. */
  const save = async (keys: string[], on: boolean) => {
    const changes = keys
      .map((key) => rows.find((row) => row.key === key))
      .filter((row): row is FeatureRow => !!row && row.editable && (row.choice === 'everyone') !== on)
      .map((row) => ({ feature: row.key, choice: on ? ('everyone' as const) : ('nobody' as const), principals: [] }));
    if (changes.length === 0) return;
    setSaving(true);
    setNotice('');
    try {
      const next = await api.save(target, changes);
      setState(next);
      const refused = Object.values(next.errors ?? {});
      if (refused.length > 0) setError(refused.join(' '));
      else {
        setError('');
        setNotice(t(on ? 'offeredNotice' : 'takenBackNotice', { count: changes.length }));
      }
    } catch (e) {
      setError(message(e, t('saveFailed')));
    } finally {
      setSaving(false);
    }
  };

  const offeredCount = rows.filter((row) => row.choice === 'everyone').length;
  // A feature's page under Features (Datasets, Vectors), for New organizations: the platform's own
  // offer names no namespace or collection.
  const hasPages = rows.some((row) => platformFeaturePage(row.key, target) !== null);

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={tc('features')}
        badge={state ? t('badge', { count: rows.length }) : undefined}
        description={wording.description}
      />
      {pickerPrefix ? <div className="-mt-3 flex flex-wrap items-center gap-4">{pickerPrefix}</div> : null}
      {error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {error}
        </Notice>
      )}
      <StatusLine marker="platform-features-notice">{notice}</StatusLine>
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
            meta={<SettingsTableClear table={table} />}
          />
          <BulkBar
            selection={selection}
            noun={t('noun')}
            plural={t('plural')}
            actions={wording.actions}
            onApply={(id) => save([...selection.selected], id === 'on')}
            skippedFor={() => rows.filter((row) => selection.selected.has(row.key) && !row.editable).length}
            change={t('thisChange')}
            disabled={saving}
          />
          <div className="org-settings-users-table-wrap">
            <table className="org-settings-users-table" data-platform-features="" data-offered-count={offeredCount}>
              <SettingsTableHead
                table={table}
                leading={
                  <SelectAllCell
                    selection={selection}
                    keys={table.shown.filter((row) => row.editable).map((row) => row.key)}
                    noun={t('noun')}
                    disabled={saving}
                  />
                }
                trailing={hasPages ? <th aria-label={t('configure')} /> : undefined}
              />
              <tbody>
                {table.shown.length === 0 && (
                  <SettingsTableNoMatch colSpan={columns.length + (hasPages ? 2 : 1)} noun={t('plural')} />
                )}
                {table.paged.pageRows.map((row) => (
                  <tr key={row.key} data-feature={row.key} className="align-top">
                    <SelectRowCell selection={selection} rowKey={row.key} label={row.label} disabled={saving || !row.editable} />
                    <td className="font-medium text-foreground">{row.label}</td>
                    <td className="text-sm text-muted-foreground">{featureDescription(row.key)}</td>
                    <td>
                      <span className="inline-flex items-center gap-2">
                        <Checkbox
                          checked={row.choice === 'everyone'}
                          disabled={!row.editable || saving}
                          aria-label={t('offerRow', { name: row.label })}
                          data-offered={row.key}
                          onCheckedChange={(checked) => void save([row.key], checked)}
                        />
                        <span className="text-xs text-muted-foreground">{offeredLabel(row)}</span>
                      </span>
                      {!row.editable && row.reason ? <p className="workspace-features-note">{row.reason}</p> : null}
                      {row.editable && !row.offered ? (
                        <p className="workspace-features-note">
                          {t('notOfferedByPlatform')}
                        </p>
                      ) : null}
                    </td>
                    {hasPages ? (
                      <td className="whitespace-nowrap text-right">
                        {(() => {
                          const href = platformFeaturePage(row.key, target);
                          return href ? (
                            <Link href={href} className="text-xs text-primary hover:underline" data-action="configure">
                              {t('configureRow', { name: row.label })}
                            </Link>
                          ) : null;
                        })()}
                      </td>
                    ) : null}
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
