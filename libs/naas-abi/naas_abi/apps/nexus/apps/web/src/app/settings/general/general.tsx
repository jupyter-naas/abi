'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { Globe, Image as ImageIcon, LogIn, Network, Palette, RefreshCw, RotateCcw, Save } from 'lucide-react';
import { getApiUrl } from '@/lib/config';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';
import { ColorChoices } from '@/components/settings/color-choices';
import { Card } from '@/components/ui/card';
import { Field } from '@/components/ui/field';
import { Notice } from '@/components/ui/notice';
import { useTenantStatus } from '@/contexts/tenant-context';
import { usePageDraft } from '@/hooks/use-page-state';
import { usePlatformSettingsAccess } from '@/hooks/use-platform-settings-access';
import { authFetch } from '@/stores/auth';
import {
  configuredColors,
  PLATFORM_GENERAL_DRAFT,
  platformAccentChoices,
  platformColorChoices,
  platformColors,
  platformColorsRequest,
  UPDATE_PLATFORM_COLORS,
} from './colors-model';
import {
  siteIdentitySections,
  siteName,
  type SiteIdentity,
  type SiteSection,
  type SiteValue,
} from './general-model';
import '@/app/account/profile/profile.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/organizations/[orgId]/settings/general/general.css';
import './general.css';

const SECTION_ICONS: Record<SiteSection['id'], typeof Globe> = {
  identity: Globe,
  logo: ImageIcon,
  'sign-in': LogIn,
  addresses: Network,
};

function Value({ value }: { value: SiteValue }) {
  switch (value.kind) {
    case 'unset':
      return <span className="platform-general-unset">—</span>;
    case 'text':
      return <span className="platform-general-text">{value.text}</span>;
    case 'url':
      return (
        <a className="platform-general-link" href={value.url} target="_blank" rel="noopener noreferrer">
          {value.url}
        </a>
      );
    case 'image':
      return (
        <span className="platform-general-image">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={value.url} alt="" className="platform-general-image-preview" />
          <a className="platform-general-link" href={value.url} target="_blank" rel="noopener noreferrer">
            {value.url}
          </a>
        </span>
      );
    case 'color':
      return (
        <span className="platform-general-color">
          <span className="platform-general-swatch" style={{ backgroundColor: value.color }} aria-hidden />
          <code>{value.color}</code>
        </span>
      );
    case 'flag':
      return <span className="platform-general-text">{value.on ? 'Shown' : 'Hidden'}</span>;
  }
}

async function readApiError(response: Response, fallback: string): Promise<string> {
  try {
    const data = await response.json();
    if (typeof data?.detail === 'string') return data.detail;
  } catch {
    // not JSON
  }
  return fallback;
}

/**
 * Platform Settings › General: the site's identity, the same for every organization
 * on this deployment. Read from the configuration (`tenant:`), so it changes there, bar
 * the colors: a platform admin (`nexus:UpdatePlatformColors`) sets the platform's own over
 * the configuration's, saved with the page's Save, kept as a draft until then.
 */
export default function PlatformGeneralPage() {
  const [site, setSite] = useState<SiteIdentity | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const { actions } = usePlatformSettingsAccess();
  const canEdit = actions?.[UPDATE_PLATFORM_COLORS] === true;
  const { reload: reloadTenant } = useTenantStatus();
  const server = useMemo(() => (site ? platformColors(site) : null), [site]);
  const draft = usePageDraft(PLATFORM_GENERAL_DRAFT, server);
  const colors = draft.values ?? server;
  const dirty = canEdit && draft.dirty.length > 0;
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await fetch(`${getApiUrl()}/api/tenant`);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      setSite((await response.json()) as SiteIdentity);
    } catch {
      setError('The site identity could not be read.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  /** Save changes: the colors (`PUT`), or back to the configuration's (`DELETE`). */
  const handleSave = async () => {
    if (!colors || !dirty) return;
    setSaveError(null);
    setSaving(true);
    try {
      const request = platformColorsRequest(colors);
      const response = await authFetch('/api/tenant/colors', {
        method: request.method,
        ...(request.method === 'PUT'
          ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request.body) }
          : {}),
      });
      if (!response.ok) throw new Error(await readApiError(response, 'The colors could not be saved.'));
      const next = (await response.json()) as SiteIdentity;
      draft.discard();
      setSite(next);
      // The shell, the sign-in page and the other platform screens read them again.
      void reloadTenant();
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'The colors could not be saved.');
    } finally {
      setSaving(false);
    }
  };

  const discard = () => {
    draft.discard();
    setSaveError(null);
  };

  const webAddress = typeof window === 'undefined' ? '' : window.location.origin;
  const sections = site
    ? siteIdentitySections(site, {
        webAddress,
        apiAddress: getApiUrl(),
      })
    : [];

  return (
    <div className="platform-general-page">
      <OrgSettingsPageHeader
        title="General"
        subtitle="The identity every organization on this platform shares: colors, name, logo, sign-in page and addresses"
        actions={
          <>
            <button
              type="button"
              className="org-settings-users-secondary-button"
              data-action="refresh"
              onClick={() => void load()}
              disabled={loading}
              title="Refresh"
              aria-label="Refresh"
            >
              <RefreshCw size={16} />
            </button>
            {canEdit ? (
              <button
                type="button"
                onClick={() => void handleSave()}
                disabled={!dirty || saving}
                // Faded until something changes, in the platform's color (--primary, which
                // Platform Settings takes from the platform's colors).
                className={
                  saved ? 'org-settings-primary-button org-settings-primary-button-saved' : 'org-settings-primary-button'
                }
              >
                <Save size={16} />
                {saved ? 'Saved!' : saving ? 'Saving...' : 'Save changes'}
              </button>
            ) : null}
          </>
        }
      />

      {saveError ? <Notice tone="error">{saveError}</Notice> : null}
      {dirty ? (
        <div className="org-settings-general-draft" role="status">
          <p className="org-settings-general-draft-text">
            {draft.conflicts.length > 0
              ? `Changed elsewhere since you began editing: ${draft.conflicts
                  .map((f) => ({ primary_color: 'Primary', accent_color: 'Accent', customized: 'Reset' })[f] ?? f)
                  .join(', ')}. Saving keeps your version.`
              : 'Unsaved changes.'}
          </p>
          <button type="button" onClick={discard} className="org-settings-general-draft-discard">
            Discard changes
          </button>
        </div>
      ) : null}

      {site ? (
        <div className="account-profile-avatar-section" data-platform-identity="">
          <div className="account-profile-avatar-wrapper">
            {site.logo_url?.trim() ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={site.logo_url} alt="Platform logo" className="account-profile-avatar-image platform-general-logo" />
            ) : (
              <div
                className="account-profile-avatar-placeholder platform-general-logo"
                style={{ backgroundColor: site.primary_color, color: '#fff' }}
                data-platform-initial=""
              >
                {site.logo_emoji?.trim() || siteName(site).charAt(0).toUpperCase()}
              </div>
            )}
          </div>
          <div className="min-w-0">
            <h3 className="account-profile-avatar-info-name">{siteName(site)}</h3>
            <p className="account-profile-avatar-info-email">
              {webAddress ? `${webAddress.replace(/^https?:\/\//, '')} · ` : ''}Shared by every organization
            </p>
            <p className="account-profile-avatar-info-hint">
              Set in the platform configuration, under <code>tenant:</code>, and applied at the next start; the
              colors are set here, over the configuration&apos;s. An organization&apos;s own logo and colors, in its
              Branding settings, take over inside it, and a workspace&apos;s colors inside the workspace.
            </p>
          </div>
        </div>
      ) : null}

      {loading && !site ? <div className="org-settings-loading">Loading…</div> : null}

      {site && colors ? (
        <Card
          title={
            <span className="flex items-center gap-2">
              <Palette size={16} className="text-muted-foreground" />
              Colors
            </span>
          }
          description="The platform's own screens: Platform Settings, the sign-in page, the page with no workspace."
          actions={
            canEdit ? (
              <button
                type="button"
                className="org-settings-users-secondary-button"
                data-action="reset-colors"
                onClick={() => draft.set(configuredColors(site))}
                disabled={!colors.customized || saving}
                title="Back to the configuration's colors (tenant:)"
              >
                <RotateCcw size={14} />
                Reset to configuration
              </button>
            ) : undefined
          }
        >
          <div className="space-y-6">
            <Field
              label="Primary Color"
              hint={`Current: ${colors.primary_color}${colors.customized ? '' : ' (configuration)'}`}
            >
              <div data-platform-colors="primary">
                <ColorChoices
                  choices={platformColorChoices(site)}
                  value={colors.primary_color}
                  onChange={(color) => draft.set({ primary_color: color, customized: true })}
                  custom
                  disabled={!canEdit || saving}
                />
              </div>
            </Field>
            <Field
              label="Accent Color"
              hint={`Current: ${colors.accent_color}${colors.customized ? '' : ' (configuration)'}`}
            >
              <div data-platform-colors="accent">
                <ColorChoices
                  choices={platformAccentChoices(site)}
                  value={colors.accent_color}
                  onChange={(color) => draft.set({ accent_color: color, customized: true })}
                  custom
                  disabled={!canEdit || saving}
                  size={16}
                  accent
                />
              </div>
            </Field>
          </div>
        </Card>
      ) : null}
      {error ? <p className="org-settings-footnote">{error}</p> : null}

      {sections.map((section) => {
        const Icon = SECTION_ICONS[section.id];
        return (
          <Card
            key={section.id}
            title={
              <span className="flex items-center gap-2">
                <Icon size={16} className="text-muted-foreground" />
                {section.title}
              </span>
            }
          >
            <dl className="platform-general-rows">
              {section.rows.map((row) => (
                <div key={row.label} className="platform-general-row">
                  <dt className="platform-general-label">
                    {row.label}
                    {row.key ? <code className="platform-general-key">{row.key}</code> : null}
                  </dt>
                  <dd className="platform-general-value">
                    <Value value={row.value} />
                  </dd>
                </div>
              ))}
            </dl>
          </Card>
        );
      })}
    </div>
  );
}
