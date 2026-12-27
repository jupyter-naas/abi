'use client';

import { useEffect, useRef, useState } from 'react';
import { useParams } from 'next/navigation';
import { ExternalLink, Eye, Save } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { selectSession, useAuthStore } from '@/stores/auth';
import { readOrganization } from '@/lib/organization-resource';
import { useOrganizationStore } from '@/stores/organization';
import { OrgSettingsPageHeader } from '../components/org-settings-page-header';
import {
  OrgBrandingSettings,
  type OrgBrandingSettingsHandle,
} from './org-branding-settings';
import { isOrgAdminRole } from '../lib/nav';
import './branding.css';

function usePersistedAuthReady(): boolean {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (useAuthStore.persist.hasHydrated()) {
      setReady(true);
      return;
    }
    return useAuthStore.persist.onFinishHydration(() => setReady(true));
  }, []);
  return ready;
}

export default function OrganizationBrandingPage() {
  const params = useParams();
  const t = useTranslations('settings.organization.branding');
  const tc = useTranslations('common');
  const orgId = params.orgId as string;
  const authReady = usePersistedAuthReady();
  const token = useAuthStore(selectSession);
  const { fetchOrganizations } = useOrganizationStore();
  const brandingRef = useRef<OrgBrandingSettingsHandle>(null);

  const [orgName, setOrgName] = useState('');
  const [orgSlug, setOrgSlug] = useState('');
  const [brandingDirty, setBrandingDirty] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    if (!authReady) return;
    if (!orgId || !token) {
      setLoading(false);
      return;
    }

    let cancelled = false;
    setLoading(true);

    const load = async () => {
      try {
        const orgRes = await readOrganization(orgId);
        if (cancelled) return;

        if (!orgRes.ok) {
          console.error('Failed to fetch organization:', orgRes.status);
          return;
        }

        const data = await orgRes.json();
        setOrgName(typeof data.name === 'string' ? data.name : '');
        setOrgSlug(typeof data.slug === 'string' ? data.slug : '');

        if (isOrgAdminRole(data.current_user_role)) {
          await fetchOrganizations();
        }
      } catch (error) {
        if (!cancelled) {
          console.error('Failed to fetch organization:', error);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    void load();

    return () => {
      cancelled = true;
    };
  }, [authReady, orgId, token, fetchOrganizations]);

  const handleSave = async () => {
    if (!brandingRef.current?.isDirty()) return;

    setSaving(true);
    setSaveError(null);

    try {
      const brandingSaved = await brandingRef.current.save();
      if (brandingSaved) {
        setSaved(true);
        setTimeout(() => setSaved(false), 2000);
      } else {
        setSaveError(t('saveFailed'));
      }
    } catch (error) {
      console.error('Failed to save branding:', error);
      setSaveError(t('saveFailed'));
    } finally {
      setSaving(false);
    }
  };

  if (!authReady || loading) {
    return <div className="org-settings-loading">{t('loading')}</div>;
  }

  return (
    <div className="org-settings-branding-page">
      <OrgSettingsPageHeader
        title={t('title')}
        subtitle={t('subtitle')}
        actions={
          <>
            {orgSlug ? (
              <a
                href={`/org/${orgSlug}/auth/login`}
                target="_blank"
                rel="noopener noreferrer"
                className="org-settings-preview-link"
              >
                <Eye size={14} />
                {t('previewLogin')}
                <ExternalLink size={12} />
              </a>
            ) : null}
            <button
              type="button"
              onClick={() => void handleSave()}
              disabled={!brandingDirty || saving}
              className={
                saved
                  ? 'org-settings-primary-button org-settings-primary-button-saved'
                  : 'org-settings-primary-button'
              }
            >
              <Save size={16} />
              {saved ? tc('savedBang') : saving ? t('saving') : t('save')}
            </button>
          </>
        }
      />

      <OrgBrandingSettings
        ref={brandingRef}
        orgId={orgId}
        orgDisplayName={orgName}
        onDirtyChange={setBrandingDirty}
      />

      {saveError ? <p className="org-settings-footnote">{saveError}</p> : null}
    </div>
  );
}
