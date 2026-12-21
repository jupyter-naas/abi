'use client';

import { useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { AnalyticsSection } from '@/components/analytics/analytics-section';
import { OrgSettingsPageHeader } from '../components/org-settings-page-header';

/** Organization Settings › Analytics: the organization's members, across its workspaces. */
export default function OrganizationAnalyticsPage() {
  const orgId = useParams().orgId as string;
  const t = useTranslations('settings.organization.analytics');
  return (
    <div className="space-y-6">
      <OrgSettingsPageHeader
        title={t('title')}
        subtitle={t('subtitle')}
      />
      {orgId ? <AnalyticsSection key={orgId} scope={{ kind: 'organization', orgId }} /> : null}
    </div>
  );
}
