'use client';

/**
 * Orchestrations in a workspace: the dashboard and the table of the jobs and workflows the
 * person may see here (the sidebar's Module and Type pickers applied), a job's page and a
 * run's panel. The same page as Platform Settings › Orchestrations, over the workspace's API.
 */
import { Suspense } from 'react';
import { useTranslations } from 'next-intl';
import { useNavText } from '@/components/shell/nav-registry';
import { Loading } from '@/components/ui/spinner';
import { JobsTab } from '@/app/settings/system/orchestrations/jobs';
import { useOrchestrationsOverview } from '@/components/orchestrations/workspace-orchestrations';

function WorkspaceOrchestrationsPage() {
  const t = useTranslations('orchestrations');
  const nav = useNavText();
  const shared = useOrchestrationsOverview();
  if (!shared) return <Loading label={t('loading')} />;
  return (
    <JobsTab
      key={shared.workspaceId}
      api={shared.api}
      title={nav.label('orchestrations')}
      description={t('description')}
      failures={shared.failures}
      onFailuresSeen={shared.markSeen}
      onStarted={shared.reload}
      pickers={false}
      dashboard
      showTrace={false}
    />
  );
}

export default function OrchestrationsRoute() {
  return (
    <div className="h-full min-h-0">
      <Suspense fallback={<Loading />}>
        <WorkspaceOrchestrationsPage />
      </Suspense>
    </div>
  );
}
