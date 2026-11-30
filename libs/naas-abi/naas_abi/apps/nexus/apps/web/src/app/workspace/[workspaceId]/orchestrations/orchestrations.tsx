'use client';

/**
 * Orchestrations in a workspace: the dashboard and the table of the jobs and workflows the
 * person may see here (the sidebar's Module and Type pickers applied), a job's page and a
 * run's panel. The same page as Platform Settings › Orchestrations, over the workspace's API.
 */
import { Suspense } from 'react';
import { Loading } from '@/components/ui/spinner';
import { JobsTab } from '@/app/settings/system/orchestrations/jobs';
import { useWorkspaceOrchestrations } from '@/components/orchestrations/workspace-orchestrations';

const DESCRIPTION = "The jobs and workflows of this workspace's modules: their schedules, runs and failures";

function WorkspaceOrchestrationsPage() {
  const shared = useWorkspaceOrchestrations();
  if (!shared) return <Loading label="Loading orchestrations…" />;
  return (
    <JobsTab
      key={shared.workspaceId}
      api={shared.api}
      title="Orchestrations"
      description={DESCRIPTION}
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
