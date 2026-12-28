'use client';

import { useTranslations } from 'next-intl';
import { AnalyticsSection } from '@/components/analytics/analytics-section';
import type { AnalyticsScope } from '@/components/analytics/scope';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';

const PLATFORM: AnalyticsScope = { kind: 'platform' };

/** Platform Settings › Analytics: the platform's usage, across every organization. */
export default function PlatformAnalyticsPage() {
  const t = useTranslations('settings.platform.analytics');
  return (
    <div className="space-y-6">
      <OrgSettingsPageHeader title={t('title')} subtitle={t('subtitle')} />
      <AnalyticsSection scope={PLATFORM} />
    </div>
  );
}
