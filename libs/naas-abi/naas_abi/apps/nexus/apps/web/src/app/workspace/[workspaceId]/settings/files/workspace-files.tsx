'use client';

import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { isOrgOfferTarget } from '@/lib/access-model/target';
import { Save } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { UserError, msg, useText, type Message, type Text } from '@/i18n/message';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import { usePageDraft } from '@/hooks/use-page-state';
import { SettingsPageHeader, SettingsTableToolbar } from '@/components/settings/settings-ui';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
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
  FILES_COLUMN_IDS,
  FILES_EXPORT_COLUMNS,
  filesCellValues,
  filesExportRow,
  filesSearchTexts,
  filesSortValue,
  isDescribedFiles,
  type FilesRow,
} from './files-model';
import {
  createOfferApi,
  type FileMode,
  type FileRow,
  type OfferApi,
  type OfferState,
} from '@/lib/access-model/workspace-offer';
import { createFeatureAccessApi, type FeatureAccessApi } from '../features/feature-access-api';
import type { FeatureAccessState, FeatureRow } from '../features/feature-access-model';

// The unsaved-changes bar of the General pages, and their Save button; the Users table.
import '@/app/organizations/[orgId]/settings/general/general.css';
import '@/app/organizations/[orgId]/settings/users/users.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import { usePolicyViewStore } from '@/components/settings/settings-policy-picker';

const DEFAULT_OFFER_API = createOfferApi();
const DEFAULT_FEATURE_API = createFeatureAccessApi();
/** The feature that is the workspace's own files (Workspace Files). */
export const FILES_FEATURE = 'files';

function message(error: unknown, fallback: Message): Text {
  return error instanceof UserError ? error.text : error instanceof Error && error.message ? error.message : fallback;
}

/**
 * Settings › Files: every kind of files the people of a workspace open, in one place, each within their
 * level. Above a workspace (#1913: an organization's access, or what a new organization starts with,
 * `workspaceId` its target): Workspace Files says whether its workspaces may
 * offer their own; the files given outside a workspace are each workspace's to give, within what its
 * admins hold (IAM bounds them by no policy above it), shown only. Workspace Files is the workspace's `files` feature (Everyone or Nobody); Organization, Platform
 * and System Files are the given sections of its offer (Off, Read, Read and write; System Files Off or
 * Read); My Files is a setting of the deployment, shown. A form: the choices wait for Save (faded until
 * something changes), the unsaved bar says so, and they are kept for a return to the page
 * (`usePageDraft`); Save writes them through IAM as the caller: a choice they may not give is
 * disabled, with why.
 */
export function WorkspaceFiles({
  workspaceId,
  offerApi = DEFAULT_OFFER_API,
  featureApi = DEFAULT_FEATURE_API,
  description,
  policyId = null,
  pickerPrefix,
}: {
  /** A workspace's id, or the target of an offer above it (`lib/access-model/target`). */
  workspaceId: string;
  /** Platform settings: the Organization picker (an organization, or New organizations).; a
   *  workspace's Settings: its Policy picker (`WorkspacePolicyPicker`). */
  pickerPrefix?: ReactNode;
  /** The policy picked atop the page (`?policy=`); "<W> access" when null. */
  policyId?: string | null;
  offerApi?: OfferApi;
  featureApi?: FeatureAccessApi;
  /** The page's line under its title. */
  description?: Text;
}) {
  const t = useTranslations('settings.workspace.files');
  const tc = useTranslations('common');
  const text = useText();
  const pages = useWorkspaceSettingsText();
  const [offer, setOffer] = useState<OfferState | null>(null);
  const [features, setFeatures] = useState<FeatureAccessState | null>(null);
  const [error, setError] = useState<Text>('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  const load = useCallback(async () => {
    try {
      const [nextOffer, nextFeatures] = await Promise.all([
        offerApi.read(workspaceId, policyId),
        featureApi.read(workspaceId, policyId).catch(() => null),
      ]);
      setOffer(nextOffer);
      setFeatures(nextFeatures);
      setError('');
    } catch (e) {
      setError(message(e, msg('settings.workspace.files.errors.read')));
    }
  }, [offerApi, featureApi, workspaceId, policyId]);

  useEffect(() => {
    setOffer(null);
    setFeatures(null);
    void load();
  }, [load]);

  const workspaceFiles: FeatureRow | null = features?.features.find((row) => row.key === FILES_FEATURE) ?? null;
  // An organization's access, or what a new organization starts with.
  const above = isOrgOfferTarget(workspaceId);

  // What the workspace holds (`workspace`: Workspace Files, Everyone or Nobody; a mode per section
  // of files), and the choices made over it, kept for a return to the page.
  const server = useMemo(() => {
    if (!offer) return null;
    const record: Record<string, string> = Object.fromEntries((offer.files ?? []).map((row) => [row.key, row.mode]));
    if (workspaceFiles) record.workspace = workspaceFiles.choice === 'everyone' ? 'everyone' : 'nobody';
    return record;
  }, [offer, workspaceFiles]);
  const draft = usePageDraft(
    workspaceId ? { scope: `workspace:${workspaceId}`, page: 'files', detail: policyId ?? undefined } : null,
    server
  );
  const values = useMemo(() => draft.values ?? server ?? {}, [draft.values, server]);
  const changed = Object.keys(values).filter((key) => server && values[key] !== server[key]);
  const dirty = changed.length > 0;
  const workspaceFilesOn = values.workspace === 'everyone';

  const choose = (key: string, value: string) => {
    setSaved(false);
    draft.set({ [key]: value });
  };

  /** Save: Workspace Files through the feature, then the sections of files in one write of the offer. */
  const save = async () => {
    setSaving(true);
    setError('');
    try {
      if (changed.includes('workspace') && workspaceFiles) {
        const next = await featureApi.save(
          workspaceId,
          [{ feature: FILES_FEATURE, choice: workspaceFilesOn ? 'everyone' : 'nobody' }],
          policyId
        );
        setFeatures(next);
        // The column's Features group follows what the policy grants: read again.
        usePolicyViewStore.getState().forget(workspaceId);
        const refused = next.errors?.[FILES_FEATURE];
        if (refused) throw new Error(refused);
      }
      const modes = Object.fromEntries(changed.filter((key) => key !== 'workspace').map((key) => [key, values[key]]));
      if (Object.keys(modes).length > 0) {
        setOffer(await offerApi.saveFiles(workspaceId, modes as Partial<Record<FileRow['key'], FileMode>>, policyId));
      }
      draft.discard();
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (e) {
      setError(message(e, msg('settings.workspace.files.errors.save')));
    } finally {
      setSaving(false);
    }
  };

  // One row per kind of files, in the page's order: Workspace, the sections of the offer, My Files.
  const rows: FilesRow[] = useMemo(() => {
    if (!offer) return [];
    const list: FilesRow[] = [
      {
        key: 'workspace',
        label: t('workspaceFiles.label'),
        description: !workspaceFiles
          ? t('workspaceFiles.disabled')
          : above
            ? t('workspaceFiles.above')
            : t('workspaceFiles.description'),
        value: workspaceFiles ? (values.workspace ?? null) : null,
        choices: workspaceFiles
          ? [
              { value: 'everyone', label: t('workspaceFiles.everyone') },
              { value: 'nobody', label: t('workspaceFiles.nobody') },
            ]
          : [],
        editable: !!workspaceFiles?.editable,
        reason: workspaceFiles && !workspaceFiles.editable ? workspaceFiles.reason : null,
        order: 0,
      },
      ...(offer.files ?? []).map((row, index) =>
        above
          ? {
              key: row.key,
              label: row.label,
              description: t('givenByEach', {
                what: isDescribedFiles(row.key) ? t(`descriptions.${row.key}`) : row.label,
              }),
              value: null,
              choices: [],
              editable: false,
              reason: null,
              order: index + 1,
              setBy: t('setInEach'),
            }
          : {
              key: row.key,
              label: row.label,
              description: isDescribedFiles(row.key)
                ? t(`descriptions.${row.key}`)
                : t('givenHere', { label: row.label }),
              value: values[row.key] ?? null,
              choices: row.modes.map((mode) => ({
                value: mode,
                label: t(`modes.${mode}`),
                hint: t(`modeHints.${mode}`),
                disabled: !row.choices.includes(mode),
              })),
              editable: row.editable,
              reason: row.editable ? null : row.reason,
              order: index + 1,
            }
      ),
    ];
    if (offer.my_files) {
      list.push({
        key: 'my_files',
        label: t('myFiles.label'),
        description: t('myFiles.description', { viewers: offer.my_files.viewers === 'read' ? 'read' : 'none' }),
        value: null,
        choices: [],
        editable: false,
        reason: null,
        order: list.length,
      });
    }
    return list;
  }, [offer, workspaceFiles, values, above, t]);
  const columns = useMemo(() => FILES_COLUMN_IDS.map((id) => ({ id, label: t(`columns.${id}`) })), [t]);
  const table = useSettingsTable({
    rows,
    columns,
    cellValues: filesCellValues,
    sortValue: filesSortValue,
    searchTexts: filesSearchTexts,
    initialSort: 'files',
  });
  const exportShown = (format: UsersExportFormat) => {
    const date = new Date().toISOString().slice(0, 10);
    const headers = FILES_EXPORT_COLUMNS.map((id) => (id === 'description' ? tc('description') : t(`columns.${id}`)));
    downloadTableExport(headers, table.shown.map(filesExportRow), format, `files_${date}`, pages.item('files'));
  };

  // One total: the kinds of files listed (Workspace, Organization, Platform, System, My Files).
  const kinds = offer ? rows.length : null;

  return (
    <>
    <SettingsPageHeader
      title={pages.item('files')}
      badge={kinds === null ? undefined : t('count', { count: kinds })}
      description={description}
      actions={
        <>
        <UsersExportMenu onExport={exportShown} disabled={table.shown.length === 0} />
        {/* The button of the General pages: faded until something changes. */}
        <button
          type="button"
          onClick={() => void save()}
          disabled={!dirty || saving}
          data-action="save"
          className={saved ? 'org-settings-primary-button org-settings-primary-button-saved' : 'org-settings-primary-button'}
        >
          <Save size={16} />
          {t('saveButton', { state: saved ? 'saved' : saving ? 'saving' : 'idle' })}
        </button>
        </>
      }
    />
    {pickerPrefix ? (
      <div className="-mt-3 flex flex-wrap items-center justify-start gap-4" data-policy-picker="">
        {pickerPrefix}
      </div>
    ) : null}
    {error && <Notice tone="error">{text(error)}</Notice>}
    {!offer ? (
      !error && <Loading label={t('loading')} />
    ) : (
      <div className="space-y-4">
        <SettingsTableToolbar
          search={table.search}
          onSearchChange={table.setSearch}
          searchPlaceholder={t('searchPlaceholder')}
          meta={<SettingsTableClear table={table} />}
        />
        <div className="org-settings-users-table-wrap">
          <table className="org-settings-users-table">
            <SettingsTableHead table={table} />
            <tbody>
              {table.shown.length === 0 && <SettingsTableNoMatch colSpan={FILES_COLUMN_IDS.length} noun={t('plural')} />}
              {table.paged.pageRows.map((row) => (
                <tr key={row.key} data-files={row.key} className="align-top">
                  <td>
                    <p className="font-medium text-foreground">{row.label}</p>
                    <p dir="auto" className="text-xs text-muted-foreground own-direction">{row.description}</p>
                  </td>
                  <td data-field="access">
                    {row.choices.length > 0 ? (
                      <>
                        <div className="workspace-features-choices" role="radiogroup" aria-label={row.label}>
                          {row.choices.map((choice) => (
                            <button
                              key={choice.value}
                              type="button"
                              role="radio"
                              aria-checked={row.value === choice.value}
                              data-choice={choice.value}
                              title={choice.hint}
                              disabled={!row.editable || choice.disabled || saving}
                              className="workspace-features-choice"
                              onClick={() => choose(row.key, choice.value)}
                            >
                              {choice.label}
                            </button>
                          ))}
                        </div>
                        {row.reason && <p className="workspace-features-note">{row.reason}</p>}
                      </>
                    ) : (
                      <span className="text-xs text-muted-foreground">{row.setBy ?? t('setByDeployment')}</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <TablePager total={table.shown.length} paged={table.paged} />
      </div>
    )}
    {/* Floats at the bottom of the window (general.css), after the rows: it moves nothing (#2067). */}
    {dirty ? (
      <div className="org-settings-general-draft" role="status">
        <p className="org-settings-general-draft-text">
          {draft.conflicts.length > 0 ? t('draft.conflicts') : tc('unsavedChanges')}
        </p>
        <button
          type="button"
          onClick={() => {
            draft.discard();
            setError('');
          }}
          disabled={saving}
          className="org-settings-general-draft-discard"
        >
          {tc('discardChanges')}
        </button>
      </div>
    ) : null}
    </>
  );
}
