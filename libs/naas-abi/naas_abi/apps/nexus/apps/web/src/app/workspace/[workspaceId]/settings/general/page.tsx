'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import {
  Camera,
  Image as ImageIcon,
  Palette,
  RefreshCw,
  Save,
  Trash2,
} from 'lucide-react';
import { Ltr } from '@/components/ui/ltr';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Field } from '@/components/ui/field';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';
import { ColorChoices } from '@/components/settings/color-choices';
import { toast } from '@/components/ui/toast';
import { useSuperadminAccess } from '@/hooks/use-superadmin-access';
import { usePermissionCache } from '@/lib/permission-cache';
import { usePageDraft } from '@/hooks/use-page-state';
import { getApiUrl } from '@/lib/config';
import { fetchCurrentBackgroundImage } from '@/lib/home-background';
import { readOrganization } from '@/lib/organization-resource';
import { existingWorkspaceGroups } from '@/lib/workspace-groups';
import { AccountPageHeader } from '@/app/account/components/account-page-header';
import { AccountSectionCard } from '@/app/account/components/account-section-card';
import { authFetch } from '@/stores/auth';
import { useOrganizationStore } from '@/stores/organization';
import {
  useWorkspaceStore,
  PRESET_COLORS,
  ACCENT_PRESET_COLORS,
  DEFAULT_THEME,
} from '@/stores/workspace';
import { readableAccentChoices } from '@/lib/accent-contrast';
import { BackgroundImageEditor, type WallpaperControl } from '../../home/components/background-image-editor';
import { resolveDeskImageUrl } from '../../home/home-desk';
import { WorkspaceConfiguration } from './workspace-configuration';
import { GitHubLinkSettings } from './github-link';
import { languageChange, languageOf } from './language';
import { LanguageFieldCard } from '@/components/settings/language-field-card';
import { reloadInNewLanguage } from '@/i18n/reload';
import { organizationChoices } from './organization-choices';
import { MoveOrganizationDialog } from './move-organization-dialog';
import { moveTargets, refreshAfterMove, type MoveChoice } from './organization-move';
import { organizationColors } from './organization-colors';
import { WorkspaceGroupSelect } from '@/app/organizations/[orgId]/settings/workspaces/workspace-group-select';
import '@/app/account/profile/profile.css';
// The unsaved-changes bar, as Organization › General shows it.
import '@/app/organizations/[orgId]/settings/general/general.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import './general.css';

const LOGO_TYPES = ['image/png', 'image/jpeg', 'image/jpg', 'image/gif', 'image/webp', 'image/svg+xml'];
const LOGO_MAX_BYTES = 5 * 1024 * 1024;
/** Same limit as the API (WorkspaceUpdate.description). */
const DESCRIPTION_MAX_LENGTH = 200;

function assetUrl(url?: string | null): string {
  if (!url) return '';
  return url.startsWith('/') ? `${getApiUrl()}${url}` : url;
}

async function readApiError(response: Response, fallback: string): Promise<string> {
  try {
    const data = await response.json();
    if (typeof data?.detail === 'string') return data.detail;
  } catch {
    // ignore parse errors
  }
  return fallback;
}

/**
 * Settings → General: the workspace's identity (name, group, slug, description,
 * and logo stored in Workspace Files like account avatars), its desk
 * wallpaper (the same editor as Home → File → Edit background image) and its
 * colors.
 */
export default function GeneralSettingsPage() {
  const t = useTranslations('settings.workspace.general');
  const tc = useTranslations('common');
  const pages = useWorkspaceSettingsText();
  const workspaces = useWorkspaceStore((state) => state.workspaces);
  const currentWorkspaceId = useWorkspaceStore((state) => state.currentWorkspaceId);
  const updateWorkspaceTheme = useWorkspaceStore((state) => state.updateWorkspaceTheme);
  const applyWorkspaceTheme = useWorkspaceStore((state) => state.applyWorkspaceTheme);

  const workspace = workspaces.find((w) => w.id === currentWorkspaceId) || null;
  const theme = workspace?.theme || DEFAULT_THEME;
  const canEdit = workspace?.currentUserRole === 'owner' || workspace?.currentUserRole === 'admin';

  const updateWorkspace = useWorkspaceStore((state) => state.updateWorkspace);
  // The name, description and group as saved, and the unsaved edits over them: kept for a
  // return to the page, as Organization › General keeps its own (lib/page-state.ts).
  const savedName = workspace?.name ?? '';
  const savedDescription = workspace?.description ?? '';
  const savedGroup = workspace?.group ?? '';
  const savedLanguage = languageOf(workspace?.language);
  const server = useMemo(
    () =>
      workspace
        ? { name: savedName, description: savedDescription, group: savedGroup, language: savedLanguage }
        : null,
    [workspace, savedName, savedDescription, savedGroup, savedLanguage]
  );
  const draft = usePageDraft(
    currentWorkspaceId ? { scope: `workspace:${currentWorkspaceId}`, page: 'general' } : null,
    server
  );
  const name = draft.values?.name ?? savedName;
  const description = draft.values?.description ?? savedDescription;
  const group = draft.values?.group ?? savedGroup;
  const language = draft.values?.language ?? savedLanguage;
  const setName = (next: string) => draft.set({ name: next });
  const setDescription = (next: string) => draft.set({ description: next });
  const setGroup = (next: string) => draft.set({ group: next });
  const setLanguage = (next: string) => draft.set({ language: next });
  const [existingGroups, setExistingGroups] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [detailsError, setDetailsError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [logoError, setLogoError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  // The wallpaper editor renders its Save / Discard / Remove in the section header.
  const [wallpaperActions, setWallpaperActions] = useState<HTMLDivElement | null>(null);
  // Remounts the inline wallpaper editor after Save/Cancel so it reloads the current wallpaper.
  const [wallpaperEditorKey, setWallpaperEditorKey] = useState(0);
  const [driveBackgroundUrl, setDriveBackgroundUrl] = useState<string | undefined>();
  // The wallpaper is saved and discarded with the rest of the page (its editor shows no buttons).
  const wallpaperControl = useRef<WallpaperControl>(null);
  const [wallpaperDirty, setWallpaperDirty] = useState(false);
  // The organization's colors, offered first among the color choices.
  const [orgColors, setOrgColors] = useState<{ name: string; value: string }[]>([]);

  const organizationId = workspace?.organizationId;
  useEffect(() => {
    setOrgColors([]);
    if (!organizationId) return;
    let cancelled = false;
    void readOrganization(organizationId)
      .then(async (response) => {
        if (!response.ok || cancelled) return;
        const org = (await response.json()) as { name?: string; primary_color?: string; accent_color?: string };
        if (!cancelled) setOrgColors(organizationColors(org));
      })
      .catch(() => {
        // No organization colors: the presets stay.
      });
    return () => {
      cancelled = true;
    };
  }, [organizationId]);

  // The organizations the caller may list, for the Organization field (read once).
  const organizations = useOrganizationStore((state) => state.organizations);
  const fetchOrganizations = useOrganizationStore((state) => state.fetchOrganizations);
  useEffect(() => {
    if (organizations.length === 0) void fetchOrganizations();
  }, [organizations.length, fetchOrganizations]);
  // Moving the workspace to another organization (#1860): the organizations the caller may
  // move it to; none keeps the field read-only.
  const platformAdmin = useSuperadminAccess() === 'authorized';
  const fetchWorkspaces = useWorkspaceStore((state) => state.fetchWorkspaces);
  const [moveTo, setMoveTo] = useState<MoveChoice | null>(null);

  const ownGroup = workspace?.group ?? '';
  useEffect(() => {
    let cancelled = false;
    void existingWorkspaceGroups(workspace?.organizationId, ownGroup).then((groups) => {
      if (!cancelled) setExistingGroups(groups);
    });
    return () => {
      cancelled = true;
    };
  }, [workspace?.organizationId, ownGroup]);

  // Another workspace: its own draft, no error of the last one.
  useEffect(() => {
    setDetailsError(null);
  }, [currentWorkspaceId]);

  // As on Home: the wallpaper lives in Workspace Files; when the theme lost
  // its pointer, ask the API for the committed file.
  const themeBackgroundUrl = resolveDeskImageUrl(theme.backgroundImageUrl);
  useEffect(() => {
    setDriveBackgroundUrl(undefined);
    if (!currentWorkspaceId || themeBackgroundUrl) return;
    let cancelled = false;
    void fetchCurrentBackgroundImage(currentWorkspaceId)
      .then((url) => {
        if (!cancelled && url) setDriveBackgroundUrl(url);
      })
      .catch(() => {
        // No wallpaper: the editor starts empty.
      });
    return () => {
      cancelled = true;
    };
  }, [currentWorkspaceId, themeBackgroundUrl]);
  const currentBackgroundUrl = themeBackgroundUrl || driveBackgroundUrl;

  if (!workspace || !currentWorkspaceId) {
    return <EmptyState framed title={tc('noWorkspaceSelected')} />;
  }

  const logoSrc = assetUrl(theme.logoUrl);

  const handleColorChange = (color: string) => {
    updateWorkspaceTheme({ primaryColor: color });
  };

  const trimmedName = name.trim();
  const trimmedDescription = description.trim();
  const trimmedGroup = group.trim();

  const detailsDirty =
    draft.dirty.length > 0 &&
    (trimmedName !== workspace.name ||
      trimmedDescription !== (workspace.description ?? '') ||
      trimmedGroup !== (workspace.group ?? '') ||
      language !== savedLanguage);
  const dirty = detailsDirty || wallpaperDirty;
  // The organization's colors first, then the presets they are not among.
  const colorChoices = [
    ...orgColors,
    ...PRESET_COLORS.filter((c) => !orgColors.some((o) => o.value.toLowerCase() === c.value.toLowerCase())),
  ];
  // An accent reads on white (the API refuses a new one that does not): the organization's
  // colors that do, then the accent presets.
  const accentChoices = readableAccentChoices([
    ...orgColors,
    ...ACCENT_PRESET_COLORS.filter((c) => !orgColors.some((o) => o.value.toLowerCase() === c.value.toLowerCase())),
  ]);

  /** Discard changes: back to the name, group, description and wallpaper the workspace holds. */
  const discardDetails = () => {
    draft.discard();
    setDetailsError(null);
    wallpaperControl.current?.discard();
  };

  /** Save changes (top right): the workspace name, group and description, then the wallpaper. */
  const handleSaveDetails = async () => {
    if (!trimmedName) {
      setDetailsError(t('errors.emptyName'));
      return;
    }
    setDetailsError(null);
    setSaving(true);
    try {
      if (wallpaperDirty && !(await wallpaperControl.current?.save())) {
        throw new Error(t('errors.wallpaper'));
      }
      if (!detailsDirty) {
        setSaved(true);
        setTimeout(() => setSaved(false), 2000);
        return;
      }
      const languageChanged = languageChange(savedLanguage, language);
      const res = await authFetch(`/api/workspaces/${currentWorkspaceId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: trimmedName,
          description: trimmedDescription,
          workspace_group: trimmedGroup,
          ...languageChanged,
        }),
      });
      if (!res.ok) throw new Error(await readApiError(res, t('errors.save')));
      updateWorkspace(currentWorkspaceId, {
        name: trimmedName,
        description: trimmedDescription,
        group: trimmedGroup || undefined,
        ...('language' in languageChanged ? { language: language || undefined } : {}),
      });
      draft.discard();
      if ('language' in languageChanged) {
        // A new language: reload, so every label shows in it (#2186).
        reloadInNewLanguage({ scopeChanged: true });
        return;
      }
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (err) {
      setDetailsError(err instanceof Error ? err.message : t('errors.save'));
    } finally {
      setSaving(false);
    }
  };

  const handleLogoUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    setLogoError(null);
    if (!LOGO_TYPES.includes(file.type)) {
      setLogoError(t('errors.logoType'));
      return;
    }
    if (file.size > LOGO_MAX_BYTES) {
      setLogoError(t('errors.logoSize'));
      return;
    }
    setUploading(true);
    try {
      const form = new FormData();
      form.append('file', file);
      const res = await authFetch(`/api/workspaces/${currentWorkspaceId}/upload-logo`, {
        method: 'POST',
        body: form,
      });
      if (!res.ok) throw new Error(await readApiError(res, t('errors.upload')));
      const data: { logo_url: string } = await res.json();
      // The API already saved it (Workspace Files): update the store only.
      applyWorkspaceTheme(currentWorkspaceId, { logoUrl: data.logo_url });
    } catch (err) {
      setLogoError(err instanceof Error ? err.message : t('errors.upload'));
    } finally {
      setUploading(false);
    }
  };

  const handleLogoRemove = async () => {
    setLogoError(null);
    try {
      const res = await authFetch(`/api/workspaces/${currentWorkspaceId}/logo`, { method: 'DELETE' });
      if (!res.ok) throw new Error(await readApiError(res, t('errors.removeLogo')));
      applyWorkspaceTheme(currentWorkspaceId, { logoUrl: '' });
    } catch (err) {
      setLogoError(err instanceof Error ? err.message : t('errors.removeLogo'));
    }
  };

  const handleResetColors = () => {
    updateWorkspaceTheme({
      primaryColor: DEFAULT_THEME.primaryColor,
      accentColor: DEFAULT_THEME.accentColor,
    });
  };

  // The Organization field: the workspace's own and, for who may move it, where it may go.
  const ownChoices = organizationChoices(organizations, workspace, t('noOrganization'));
  const moveTargetChoices = moveTargets(organizations, workspace, platformAdmin);
  const organizationFieldChoices =
    moveTargetChoices.length === 0
      ? ownChoices
      : [
          ...ownChoices.filter((choice) => choice.id === (workspace.organizationId ?? '')),
          ...moveTargetChoices,
        ].sort((a, b) => a.label.localeCompare(b.label));
  const ownOrganization = ownChoices.find((choice) => choice.id === (workspace.organizationId ?? '')) ?? {
    id: '',
    label: t('noOrganization'),
  };
  const handleMoved = async (to: MoveChoice) => {
    await refreshAfterMove({
      fetchWorkspaces,
      fetchOrganizations,
      invalidatePermissions: () => usePermissionCache.getState().invalidate(),
    });
    setMoveTo(null);
    toast({ tone: 'success', title: t('moved', { workspace: workspace.name, organization: to.label }) });
  };

  return (
    <div className="workspace-general space-y-6">
      <AccountPageHeader
        title={pages.item('general')}
        subtitle={t('subtitle')}
        actions={
          canEdit ? (
            <button
              type="button"
              onClick={() => void handleSaveDetails()}
              disabled={!dirty || saving}
              // The button of Organization › General: faded until something changes, in the
              // workspace's color (--primary, which the workspace's Settings set).
              className={
                saved ? 'org-settings-primary-button org-settings-primary-button-saved' : 'org-settings-primary-button'
              }
            >
              <Save size={16} />
              {t('saveButton', { state: saved ? 'saved' : saving ? 'saving' : 'idle' })}
            </button>
          ) : undefined
        }
      />

      {(detailsError || logoError) && (
        <Notice tone="error">{detailsError || logoError}</Notice>
      )}
      {canEdit && dirty ? (
        <div className="org-settings-general-draft" role="status">
          <p className="org-settings-general-draft-text">
            {draft.conflicts.length > 0
              ? t('draft.conflicts', {
                  fields: draft.conflicts
                    .map((f) => ({ name: tc('name'), description: tc('description'), group: t('fields.group'), language: t('language.title') })[f] ?? f)
                    .join(', '),
                })
              : tc('unsavedChanges')}
          </p>
          <button type="button" onClick={discardDetails} className="org-settings-general-draft-discard">
            {tc('discardChanges')}
          </button>
        </div>
      ) : null}

      <div className="account-profile-avatar-section">
        <div className="account-profile-avatar-wrapper">
          <input
            ref={fileInputRef}
            type="file"
            accept={LOGO_TYPES.join(',')}
            onChange={(event) => void handleLogoUpload(event)}
            className="account-profile-avatar-input"
          />
          {logoSrc ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={logoSrc}
              alt={t('logo.alt')}
              className="account-profile-avatar-image workspace-logo-square"
            />
          ) : (
            <div
              className="account-profile-avatar-placeholder workspace-logo-square"
              style={{ backgroundColor: theme.primaryColor, color: '#fff' }}
            >
              {(trimmedName || workspace.name).charAt(0).toUpperCase()}
            </div>
          )}
          {canEdit && (
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
              className="account-profile-avatar-upload-button"
              title={t('logo.upload')}
              aria-label={t('logo.upload')}
            >
              {uploading ? (
                <RefreshCw size={16} className="account-profile-avatar-upload-button-spin" />
              ) : (
                <Camera size={16} />
              )}
            </button>
          )}
        </div>
        <div className="min-w-0">
          <h3 className="account-profile-avatar-info-name">{workspace.name}</h3>
          <p className="account-profile-avatar-info-email">
            <Ltr>
              {workspace.slug ? `/${workspace.slug} · ` : ''}
              {workspace.id}
            </Ltr>
            {workspace.currentUserRole ? ` · ${t('yourRole', { role: workspace.currentUserRole })}` : ''}
          </p>
          <p className="account-profile-avatar-info-hint">
            {t('logo.hint')}
          </p>
          {logoSrc && canEdit && (
            <button
              type="button"
              onClick={() => void handleLogoRemove()}
              className="mt-1 flex items-center gap-1.5 px-3 py-2 text-sm text-red-500 transition-colors hover:bg-red-500/10"
            >
              <Trash2 size={14} />
              {t('logo.remove')}
            </button>
          )}
        </div>
      </div>

      <AccountSectionCard padded stack>
        <div className="account-profile-form-grid">
          <div className="account-profile-field">
            <label className="account-profile-field-label" htmlFor="workspace-name">
              {tc('name')}
            </label>
            <input
              id="workspace-name"
              type="text"
              value={name}
              onChange={(event) => setName(event.target.value)}
              maxLength={200}
              disabled={!canEdit || saving}
              className="account-profile-field-input"
            />
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label" htmlFor="workspace-slug">
              {t('fields.slug')}
            </label>
            <input
              id="workspace-slug"
              type="text"
              value={workspace.slug ?? ''}
              readOnly
              disabled
              className="account-profile-field-input"
            />
          </div>
          {/* The organization the workspace belongs to, before its group. Choosing another one
              asks to move the workspace there (a confirmation reads what the move changes);
              read-only for a caller who may move it nowhere. */}
          <div className="account-profile-field" data-workspace-organization="">
            <label className="account-profile-field-label" htmlFor="workspace-organization">
              {tc('organization')}
            </label>
            <select
              id="workspace-organization"
              value={workspace.organizationId ?? ''}
              disabled={moveTargetChoices.length === 0}
              onChange={(event) => {
                const target = moveTargetChoices.find((choice) => choice.id === event.target.value);
                if (target) setMoveTo(target);
              }}
              className="account-profile-field-input"
            >
              {organizationFieldChoices.map((org) => (
                <option key={org.id} value={org.id}>
                  {org.label}
                </option>
              ))}
            </select>
            {moveTargetChoices.length > 0 ? (
              <p className="account-profile-field-hint">
                {t('fields.organizationHint')}
              </p>
            ) : null}
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label" htmlFor="workspace-group">
              {t('fields.group')}
            </label>
            <WorkspaceGroupSelect
              id="workspace-group"
              value={group}
              onChange={setGroup}
              existingGroups={existingGroups}
              disabled={!canEdit || saving}
            />
          </div>
          {/* No Owner here: nothing assigns it any more (ADR access levels and groups). Who
              administers the workspace is its group "<W> admins" (Access › Groups). */}
        </div>
        <div className="account-profile-field">
          <div className="account-profile-bio-header">
            <label className="account-profile-field-label" htmlFor="workspace-description">
              {tc('description')}
            </label>
            <span className="account-profile-bio-count"><Ltr>{description.length} / {DESCRIPTION_MAX_LENGTH}</Ltr></span>
          </div>
          <textarea
            id="workspace-description"
            value={description}
            onChange={(event) => setDescription(event.target.value.slice(0, DESCRIPTION_MAX_LENGTH))}
            placeholder={t('fields.descriptionPlaceholder')}
            rows={4}
            maxLength={DESCRIPTION_MAX_LENGTH}
            disabled={!canEdit || saving}
            className="account-profile-field-textarea"
          />
        </div>
      </AccountSectionCard>

      {/* #2186: the language of the people who chose none (Account › Appearance). Not set: the
          organization's applies. */}
      <LanguageFieldCard
        id="workspace-language"
        title={t('language.title')}
        label={t('language.label')}
        hint={t('language.hint')}
        value={language}
        onChange={setLanguage}
        notSetLabel={t('language.notSet')}
        disabled={!canEdit || saving}
      />

      <Card
        title={
          <span className="flex items-center gap-2">
            <ImageIcon size={16} className="text-muted-foreground" />
            {t('wallpaper.title')}
          </span>
        }
        actions={canEdit ? <div ref={setWallpaperActions} /> : undefined}
      >
        {canEdit ? (
          <>
            <p className="mb-3 text-sm text-muted-foreground">{t('wallpaper.hint')}</p>
            <BackgroundImageEditor
              key={wallpaperEditorKey}
              open
              workspaceId={currentWorkspaceId}
              currentBackgroundUrl={currentBackgroundUrl}
              onClose={() => setWallpaperEditorKey((key) => key + 1)}
              onSaved={(backgroundImageUrl) =>
                applyWorkspaceTheme(currentWorkspaceId, { backgroundImageUrl })
              }
              onRemoved={() => {
                setDriveBackgroundUrl(undefined);
                applyWorkspaceTheme(currentWorkspaceId, { backgroundImageUrl: '' });
              }}
              actionsContainer={wallpaperActions}
              control={wallpaperControl}
              onDirtyChange={setWallpaperDirty}
              keepAs={{ scope: `workspace:${currentWorkspaceId}`, page: 'general', detail: 'wallpaper' }}
            />
          </>
        ) : (
          <p className="text-sm text-muted-foreground">{t('wallpaper.readOnly')}</p>
        )}
      </Card>

      <Card
        title={
          <span className="flex items-center gap-2">
            <Palette size={16} className="text-muted-foreground" />
            {t('colors.title')}
          </span>
        }
        actions={
          <Button variant="secondary" size="sm" onClick={handleResetColors}>
            <RefreshCw size={14} />
            {t('colors.reset')}
          </Button>
        }
      >
        <div className="space-y-6">
          <Field label={t('colors.primary')} hint={t('colors.current', { color: theme.primaryColor })}>
            <ColorChoices choices={colorChoices} value={theme.primaryColor} onChange={handleColorChange} custom />
          </Field>

          <Field label={t('colors.accent')} hint={t('colors.current', { color: theme.accentColor || t('colors.notSet') })}>
            <ColorChoices
              choices={accentChoices}
              value={theme.accentColor ?? ''}
              onChange={(color) => updateWorkspaceTheme({ accentColor: color })}
              size={16}
              accent
            />
          </Field>
        </div>
      </Card>

      {/* #2210: where the workspace's module is published by pull request. */}
      {canEdit && workspace && <GitHubLinkSettings workspaceId={workspace.id} />}

      {canEdit && workspace && <WorkspaceConfiguration workspaceId={workspace.id} />}

      <MoveOrganizationDialog
        workspaceId={workspace.id}
        workspaceName={workspace.name}
        from={ownOrganization}
        to={moveTo}
        onCancel={() => setMoveTo(null)}
        onMoved={handleMoved}
      />
    </div>
  );
}
