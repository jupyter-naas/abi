'use client';

import { useEffect, useRef, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { Brush, Camera, Check, Palette, Save, Trash2 } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Field } from '@/components/ui/field';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';
import { authFetch } from '@/stores/auth';
import { readOrganization } from '@/lib/organization-resource';
import { ACCENT_PRESET_COLORS, DEFAULT_THEME, PRESET_COLORS } from '@/stores/workspace';
import { readableAccent } from '@/lib/accent-contrast';

// The accent a new workspace starts with: the default one, made readable on white (the API
// refuses a new accent that is not).
const DEFAULT_ACCENT = readableAccent(DEFAULT_THEME.accentColor ?? '') ?? '';
import { AccountPageHeader } from '@/app/account/components/account-page-header';
import { AccountSectionCard } from '@/app/account/components/account-section-card';
import { orgSettingsSectionPath } from '../../lib/nav';
import { WorkspaceGroupSelect } from '../workspace-group-select';
import { WorkspaceOwnerSelect } from '../workspace-owner-select';
import {
  catalogSeedPayload,
  WorkspaceInstancesSection,
  type CatalogSeedDraft,
} from '../workspace-instances-section';
import { useAuthStore } from '@/stores/auth';
import { adminRefusal, workspaceCreateBody } from '@/lib/access-model/workspace-create';
import { slugify, WORKSPACE_SLUG } from './slug';
import '@/app/account/profile/profile.css';
import '@/app/workspace/[workspaceId]/settings/general/general.css';
import '../workspaces.css';
// The creation pages' buttons: Cancel (secondary) then Create (primary, faded until it may create).
import '@/app/organizations/[orgId]/settings/users/users.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';

const LOGO_TYPES = ['image/png', 'image/jpeg', 'image/jpg', 'image/gif', 'image/webp', 'image/svg+xml'];
const LOGO_MAX_BYTES = 5 * 1024 * 1024;
/** Same limit as the API (WorkspaceCreate.description). */
const DESCRIPTION_MAX_LENGTH = 200;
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
 * Create workspace (Organization Settings > Workspaces), laid out like
 * Workspace Settings > General: logo, name, group, slug, description and
 * colors. Save (top right) creates it; the cross closes without saving. The
 * slug follows the name until edited. The group is picked from the
 * organization's groups, or typed as a new one. The logo is uploaded right
 * after the workspace exists, into Workspace Files
 * (``.settings/logos/logo.<ext>``); the desk wallpaper is set in General
 * once the workspace exists. The workspace admin is picked from the
 * organization's people, the creator by default (`admin_id`): they join
 * "<W> admins" and "<W> workspace". No Owner is picked: nothing assigns it.
 * No feature is picked here: what the workspace offers is its access policy,
 * "<W> access", edited once it exists.
 */
export default function OrgCreateWorkspacePage() {
  const params = useParams();
  const router = useRouter();
  const orgId = params.orgId as string;
  const listHref = orgSettingsSectionPath(orgId, 'workspaces');
  const currentUserId = useAuthStore((state) => state.user?.id);

  const [name, setName] = useState('');
  const [group, setGroup] = useState('');
  const [existingGroups, setExistingGroups] = useState<string[]>([]);
  const [slug, setSlug] = useState('');
  const [slugEdited, setSlugEdited] = useState(false);
  const [description, setDescription] = useState('');
  const [primaryColor, setPrimaryColor] = useState(DEFAULT_THEME.primaryColor);
  const [accentColor, setAccentColor] = useState(DEFAULT_ACCENT);
  const [logoFile, setLogoFile] = useState<File | null>(null);
  const [logoPreview, setLogoPreview] = useState('');
  const [adminId, setAdminId] = useState('');
  const [catalogSeedDraft, setCatalogSeedDraft] = useState<CatalogSeedDraft>({});
  const [error, setError] = useState('');
  // A refusal about the workspace admin picked (400), shown at the picker.
  const [adminError, setAdminError] = useState('');
  const [creating, setCreating] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Groups already used in this organization, for the Group dropdown.
  useEffect(() => {
    if (!orgId) return;
    let cancelled = false;
    void authFetch(`/api/organizations/${orgId}/workspaces`)
      .then(async (res) => {
        if (!res.ok || cancelled) return;
        const rows: { workspace_group?: string | null }[] = await res.json();
        const groups = new Set(
          rows.map((row) => row.workspace_group?.trim()).filter(Boolean) as string[]
        );
        setExistingGroups([...groups].sort((a, b) => a.localeCompare(b)));
      })
      .catch(() => {
        // No suggestions: "New group" still works.
      });
    return () => {
      cancelled = true;
    };
  }, [orgId]);

  // Default workspace colours from organization branding (UI chrome stays on org colours via SettingsLayoutRoot).
  useEffect(() => {
    if (!orgId) return;
    let cancelled = false;
    void readOrganization(orgId)
      .then(async (res) => {
        if (!res.ok || cancelled) return;
        const data = await res.json();
        const orgPrimary = (data.primary_color ?? data.primaryColor) as string | undefined;
        const orgAccent = (data.accent_color ?? data.accentColor) as string | undefined;
        setPrimaryColor((current) =>
          current === DEFAULT_THEME.primaryColor && orgPrimary ? orgPrimary : current
        );
        setAccentColor((current) => {
          if (current !== DEFAULT_ACCENT) return current;
          const fromOrg = orgAccent || orgPrimary;
          if (fromOrg) return readableAccent(fromOrg) ?? fromOrg;
          return current;
        });
      })
      .catch(() => {
        // Keep platform defaults for the new workspace payload.
      });
    return () => {
      cancelled = true;
    };
  }, [orgId]);

  useEffect(() => {
    if (currentUserId && !adminId) setAdminId(currentUserId);
  }, [currentUserId, adminId]);

  useEffect(() => {
    if (!logoFile) {
      setLogoPreview('');
      return;
    }
    const url = URL.createObjectURL(logoFile);
    setLogoPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [logoFile]);

  const trimmedName = name.trim();
  const effectiveSlug = slugEdited ? slug : slugify(name);
  const slugValid = WORKSPACE_SLUG.test(effectiveSlug);
  const canCreate = trimmedName.length > 0 && slugValid && !creating;

  const pickLogo = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    if (!LOGO_TYPES.includes(file.type)) {
      setError('Please choose a PNG, JPG, GIF, WEBP or SVG image.');
      return;
    }
    if (file.size > LOGO_MAX_BYTES) {
      setError('The logo must be less than 5MB.');
      return;
    }
    setError('');
    setLogoFile(file);
  };

  const handleCreate = async () => {
    if (!canCreate) return;
    setError('');
    setAdminError('');
    setCreating(true);
    const catalog_seed = catalogSeedPayload(catalogSeedDraft);
    try {
      const res = await authFetch('/api/workspaces', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(
          workspaceCreateBody({
            name: trimmedName,
            slug: effectiveSlug,
            organizationId: orgId,
            adminId,
            creatorId: currentUserId,
            group,
            description,
            primaryColor,
            accentColor,
            catalogSeed: catalog_seed,
          })
        ),
      });
      if (!res.ok) {
        const detail = await readApiError(res, `Failed to create the workspace (HTTP ${res.status}).`);
        const aboutAdmin = adminRefusal(res.status, detail);
        if (aboutAdmin) {
          setAdminError(aboutAdmin);
          setCreating(false);
          return;
        }
        throw new Error(detail);
      }
      const workspace: { id: string } = await res.json();
      if (logoFile) {
        const form = new FormData();
        form.append('file', logoFile);
        const upload = await authFetch(`/api/workspaces/${workspace.id}/upload-logo`, {
          method: 'POST',
          body: form,
        });
        if (!upload.ok) {
          throw new Error(
            `Workspace created, but the logo could not be uploaded: ${await readApiError(
              upload,
              `HTTP ${upload.status}`
            )}. Upload it from the workspace settings.`
          );
        }
      }
      router.push(listHref);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : 'Failed to create the workspace');
      setCreating(false);
    }
  };

  const selectedRing = 'ring-2 ring-foreground ring-offset-2 ring-offset-background';
  const isCustomColor = !PRESET_COLORS.some((c) => c.value === primaryColor);

  return (
    <div className="workspace-general org-create-workspace space-y-6">
      <AccountPageHeader
        title="Create workspace"
        subtitle="Add a workspace to this organization. Pick its workspace admin (you, by default) and optional instances; org admins reach every workspace."
        actions={
          <div className="org-create-workspace-actions">
            <button
              type="button"
              onClick={() => router.push(listHref)}
              disabled={creating}
              className="org-settings-users-secondary-button"
              data-action="cancel"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => void handleCreate()}
              disabled={!canCreate}
              className="org-settings-primary-button"
              data-action="create"
            >
              <Save size={16} />
              {creating ? 'Creating...' : 'Create workspace'}
            </button>
          </div>
        }
      />

      {error && <Notice tone="error">{error}</Notice>}

      <div className="account-profile-avatar-section">
        <div className="account-profile-avatar-wrapper">
          <input
            ref={fileInputRef}
            type="file"
            accept={LOGO_TYPES.join(',')}
            onChange={pickLogo}
            className="account-profile-avatar-input"
          />
          {logoPreview ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={logoPreview}
              alt=""
              className="account-profile-avatar-image workspace-logo-square"
            />
          ) : (
            <div
              className="account-profile-avatar-placeholder workspace-logo-square"
              style={{ backgroundColor: primaryColor, color: '#fff' }}
            >
              {(trimmedName || '?').charAt(0).toUpperCase()}
            </div>
          )}
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={creating}
            className="account-profile-avatar-upload-button"
            title="Choose a logo"
            aria-label="Choose a logo"
          >
            <Camera size={16} />
          </button>
        </div>
        <div className="min-w-0">
          <h3 className="account-profile-avatar-info-name">{trimmedName || 'New workspace'}</h3>
          <p className="account-profile-avatar-info-email">/{effectiveSlug || 'slug'}</p>
          <p className="account-profile-avatar-info-hint">
            Logo: PNG, JPG, GIF, WEBP or SVG, max 5MB, uploaded when the workspace is created.
            Without a logo, the first letter of the name is shown.
          </p>
          {logoFile && (
            <button
              type="button"
              onClick={() => setLogoFile(null)}
              className="mt-1 flex items-center gap-1.5 px-3 py-2 text-sm text-red-500 transition-colors hover:bg-red-500/10"
            >
              <Trash2 size={14} />
              Remove logo
            </button>
          )}
        </div>
      </div>

      <AccountSectionCard padded stack>
        <div className="account-profile-form-grid">
          {/* As Workspace › General: Name and Slug side by side, then Workspace Group. */}
          <div className="account-profile-field">
            <label className="account-profile-field-label" htmlFor="create-workspace-name">
              Name
            </label>
            <input
              id="create-workspace-name"
              type="text"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Name"
              maxLength={200}
              disabled={creating}
              className="account-profile-field-input"
              autoFocus
            />
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label" htmlFor="create-workspace-slug">
              Slug
            </label>
            <input
              id="create-workspace-slug"
              type="text"
              value={effectiveSlug}
              onChange={(event) => {
                setSlugEdited(true);
                setSlug(event.target.value.toLowerCase());
              }}
              placeholder="workspace-slug"
              maxLength={100}
              disabled={creating}
              className="account-profile-field-input"
            />
            {effectiveSlug && !slugValid && (
              <span className="account-profile-field-label org-create-workspace-hint">
                Lowercase letters, digits and dashes; at least two characters, no dash at either
                end.
              </span>
            )}
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label" htmlFor="create-workspace-group">
              Workspace Group
            </label>
            <WorkspaceGroupSelect
              id="create-workspace-group"
              value={group}
              onChange={setGroup}
              existingGroups={existingGroups}
              disabled={creating}
            />
          </div>
          <div className="account-profile-field" data-field="workspace-admin">
            <label className="account-profile-field-label">Workspace admin</label>
            <WorkspaceOwnerSelect
              orgId={orgId}
              value={adminId}
              onChange={(id) => {
                setAdminId(id);
                setAdminError('');
              }}
              disabled={creating}
              role="admin"
            />
            {adminError && (
              <span className="account-profile-field-label org-create-workspace-hint" role="alert" data-admin-error="">
                {adminError}
              </span>
            )}
          </div>
        </div>
        <div className="account-profile-field">
          <div className="account-profile-bio-header">
            <label className="account-profile-field-label" htmlFor="create-workspace-description">
              Description
            </label>
            <span className="account-profile-bio-count">
              {description.length} / {DESCRIPTION_MAX_LENGTH}
            </span>
          </div>
          <textarea
            id="create-workspace-description"
            value={description}
            onChange={(event) => setDescription(event.target.value.slice(0, DESCRIPTION_MAX_LENGTH))}
            placeholder="What is this workspace for?"
            rows={4}
            maxLength={DESCRIPTION_MAX_LENGTH}
            disabled={creating}
            className="account-profile-field-textarea"
          />
        </div>
      </AccountSectionCard>

      <WorkspaceInstancesSection
        orgId={orgId}
        draft={catalogSeedDraft}
        onDraftChange={setCatalogSeedDraft}
        disabled={creating}
      />

      <Card
        title={
          <span className="flex items-center gap-2">
            <Palette size={16} className="text-muted-foreground" />
            Colors
          </span>
        }
      >
        <div className="space-y-6">
          <Field label="Primary Color" hint={`Current: ${primaryColor}`}>
            <div className="flex flex-wrap gap-3">
              {PRESET_COLORS.map((color) => (
                <button
                  key={color.value}
                  type="button"
                  onClick={() => setPrimaryColor(color.value)}
                  className={cn(
                    'flex h-10 w-10 items-center justify-center transition-transform hover:scale-110',
                    primaryColor === color.value && selectedRing
                  )}
                  style={{ backgroundColor: color.value }}
                  title={color.name}
                >
                  {primaryColor === color.value && <Check size={18} className="text-white" />}
                </button>
              ))}

              <div className="relative">
                <input
                  type="color"
                  value={primaryColor}
                  onChange={(e) => setPrimaryColor(e.target.value)}
                  className="absolute inset-0 h-10 w-10 cursor-pointer opacity-0"
                  title="Custom color"
                />
                <div
                  className={cn(
                    'flex h-10 w-10 items-center justify-center border-2 border-dashed border-muted-foreground/50',
                    isCustomColor && selectedRing
                  )}
                  style={{ backgroundColor: isCustomColor ? primaryColor : 'transparent' }}
                >
                  {isCustomColor ? (
                    <Check size={18} className="text-white" />
                  ) : (
                    <Brush size={16} className="text-muted-foreground" />
                  )}
                </div>
              </div>
            </div>
          </Field>

          <Field label="Accent Color" hint={`Current: ${accentColor || 'Not set'}`}>
            <div className="flex flex-wrap gap-3">
              {ACCENT_PRESET_COLORS.map((color) => (
                <button
                  key={color.value}
                  type="button"
                  onClick={() => setAccentColor(color.value)}
                  className={cn(
                    'flex h-10 w-10 items-center justify-center transition-transform hover:scale-110',
                    accentColor === color.value && selectedRing
                  )}
                  style={{ backgroundColor: color.value }}
                  title={color.name}
                >
                  {accentColor === color.value && <Check size={16} className="text-white" />}
                </button>
              ))}
            </div>
          </Field>
        </div>
      </Card>
    </div>
  );
}
