'use client';

import { WORKSPACE_PAGE_DESCRIPTIONS } from '@/components/settings/settings-page-descriptions';
import { useParams } from 'next/navigation';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import { AnalyticsSection } from '@/components/analytics/analytics-section';
import { SettingsPageHeader } from '@/components/settings/settings-ui';

/** Workspace Settings › Analytics: the workspace's members, in this workspace. */
export default function WorkspaceAnalyticsPage() {
  const workspaceId = useParams().workspaceId as string;
  const pages = useWorkspaceSettingsText();
  return (
    <div className="space-y-6">
      <SettingsPageHeader title={pages.item('analytics')} description={WORKSPACE_PAGE_DESCRIPTIONS['/settings/analytics']} />
      {workspaceId ? <AnalyticsSection key={workspaceId} scope={{ kind: 'workspace', workspaceId }} /> : null}
    </div>
  );
}
