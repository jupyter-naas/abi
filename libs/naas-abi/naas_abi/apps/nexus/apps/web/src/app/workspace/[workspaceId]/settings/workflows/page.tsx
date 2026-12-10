'use client';

/**
 * Workspace settings › Workflows is gone: the platform lists every workflow and pipeline
 * (Platform settings › Resources › Workflows), a workspace enables them in Settings › Modules and
 * Settings › Orchestrations. An old link lands on Orchestrations, its query kept.
 */
import { useEffect } from 'react';
import { useParams, useRouter, useSearchParams } from 'next/navigation';

export default function WorkflowsSettingsMoved() {
  const workspaceId = useParams()?.workspaceId as string | undefined;
  const query = useSearchParams()?.toString() ?? '';
  const router = useRouter();
  useEffect(() => {
    if (!workspaceId) return;
    const page = `/workspace/${encodeURIComponent(workspaceId)}/settings/orchestrations`;
    router.replace(query ? `${page}?${query}` : page);
  }, [workspaceId, query, router]);
  return null;
}
