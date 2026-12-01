'use client';

/** Settings › Workflows is Settings › Orchestrations now: an old link lands there, its query kept. */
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
