'use client';

import { Globe, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { OrgSettingsPageHeader } from '../components/org-settings-page-header';
import { OrgSettingsSectionCard } from '../components/org-settings-section-card';
import '../components/org-settings-components.css';
import './domains.css';

export default function OrgDomainsPage() {
  const t = useTranslations('settings.organization.domains');
  return (
    <div className="org-settings-domains-page">
      <OrgSettingsPageHeader
        title={t('title')}
        subtitle={t('subtitle')}
        actions={
          <button type="button" className="org-settings-primary-button">
            <Plus size={16} />
            {t('add')}
          </button>
        }
      />

      <OrgSettingsSectionCard padded>
        <div className="org-settings-empty">
          <div className="org-settings-empty-icon">
            <Globe size={24} />
          </div>
          <h3 className="org-settings-empty-title">{t('emptyTitle')}</h3>
          <p className="org-settings-empty-body">
            {t('emptyBody')}
          </p>
        </div>
      </OrgSettingsSectionCard>

      <p className="org-settings-footnote">{t('comingSoon')}</p>
    </div>
  );
}
