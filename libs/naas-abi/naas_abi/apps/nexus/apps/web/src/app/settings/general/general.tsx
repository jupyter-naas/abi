'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { Globe, Image as ImageIcon, LogIn, Network, Palette, RefreshCw, RotateCcw, Save } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, UserError, useText, type Text } from '@/i18n/message';
import { getApiUrl } from '@/lib/config';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';
import { ColorChoices } from '@/components/settings/color-choices';
import { Ltr } from '@/components/ui/ltr';
import { Card } from '@/components/ui/card';
import { Field } from '@/components/ui/field';
import { Notice } from '@/components/ui/notice';
import { useTenantStatus } from '@/contexts/tenant-context';
import { usePageDraft } from '@/hooks/use-page-state';
import { usePlatformSettingsAccess } from '@/hooks/use-platform-settings-access';
import { authFetch } from '@/stores/auth';
import { readApiError } from '../lib/page-helpers';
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
  const t = useTranslations('settings.platform.general');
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
          <code dir="ltr">{value.color}</code>
        </span>
      );
    case 'flag':
      return <span className="platform-general-text">{value.on ? t('shown') : t('hidden')}</span>;
  }
}

/**
 * Platform Settings › General: the site's identity, the same for every organization
 * on this deployment. Read from the configuration (`tenant:`), so it changes there, bar
 * the colors: a platform admin (`nexus:UpdatePlatformColors`) sets the platform's own over
 * the configuration's, saved with the page's Save, kept as a draft until then.
 */
export default function PlatformGeneralPage() {
  const t = useTranslations('settings.platform.general');
  const tc = useTranslations('common');
  const text = useText();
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
  const [saveError, setSaveError] = useState<Text | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await fetch(`${getApiUrl()}/api/tenant`);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      setSite((await response.json()) as SiteIdentity);
    } catch {
      setError(t('readFailed'));
    } finally {
      setLoading(false);
    }
  }, [t]);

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
      if (!response.ok) {
        const reason = await readApiError(response, msg('settings.platform.general.saveFailed'));
        throw typeof reason === 'string' ? new Error(reason) : new UserError(reason);
      }
      const next = (await response.json()) as SiteIdentity;
      draft.discard();
      setSite(next);
      // The shell, the sign-in page and the other platform screens read them again.
      void reloadTenant();
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (err) {
      setSaveError(
        err instanceof UserError
          ? err.text
          : err instanceof Error
            ? err.message
            : msg('settings.platform.general.saveFailed')
      );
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
        title={t('title')}
        subtitle={t('subtitle')}
        actions={
          <>
            <button
              type="button"
              className="org-settings-users-secondary-button"
              data-action="refresh"
              onClick={() => void load()}
              disabled={loading}
              title={tc('refresh')}
              aria-label={tc('refresh')}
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
                {saved ? tc('savedBang') : saving ? t('saving') : tc('saveChanges')}
              </button>
            ) : null}
          </>
        }
      />

      {saveError ? <Notice tone="error">{text(saveError)}</Notice> : null}
      {dirty ? (
        <div className="org-settings-general-draft" role="status">
          <p className="org-settings-general-draft-text">
            {draft.conflicts.length > 0
              ? t('conflicts', {
                  fields: draft.conflicts
                    .map((f) =>
                      f === 'primary_color' || f === 'accent_color' || f === 'customized' ? t(`conflictFields.${f}`) : f
                    )
                    .join(', '),
                })
              : tc('unsavedChanges')}
          </p>
          <button type="button" onClick={discard} className="org-settings-general-draft-discard">
            {tc('discardChanges')}
          </button>
        </div>
      ) : null}

      {site ? (
        <div className="account-profile-avatar-section" data-platform-identity="">
          <div className="account-profile-avatar-wrapper">
            {site.logo_url?.trim() ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={site.logo_url} alt={t('logoAlt')} className="account-profile-avatar-image platform-general-logo" />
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
              {webAddress
                ? t('sharedAt', { address: webAddress.replace(/^https?:\/\//, '') })
                : t('shared')}
            </p>
            <p className="account-profile-avatar-info-hint">
              {t.rich('identityHint', { code: (chunks) => <code dir="ltr">{chunks}</code> })}
            </p>
          </div>
        </div>
      ) : null}

      {loading && !site ? <div className="org-settings-loading">{tc('loading')}</div> : null}

      {site && colors ? (
        <Card
          title={
            <span className="flex items-center gap-2">
              <Palette size={16} className="text-muted-foreground" />
              {t('colors')}
            </span>
          }
          description={t('colorsHint')}
          actions={
            canEdit ? (
              <button
                type="button"
                className="org-settings-users-secondary-button"
                data-action="reset-colors"
                onClick={() => draft.set(configuredColors(site))}
                disabled={!colors.customized || saving}
                title={t('resetTitle')}
              >
                <RotateCcw size={14} />
                {t('reset')}
              </button>
            ) : undefined
          }
        >
          <div className="space-y-6">
            <Field
              label={t('primaryColor')}
              hint={t('current', { color: colors.primary_color, configured: colors.customized ? 'no' : 'yes' })}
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
              label={t('accentColor')}
              hint={t('current', { color: colors.accent_color, configured: colors.customized ? 'no' : 'yes' })}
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
                {t(`sections.${section.id}`)}
              </span>
            }
          >
            <dl className="platform-general-rows">
              {section.rows.map((row) => (
                <div key={row.id} className="platform-general-row">
                  <dt className="platform-general-label">
                    {t(`rows.${row.id}`)}
                    {row.key ? <code className="platform-general-key"><Ltr>{row.key}</Ltr></code> : null}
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
