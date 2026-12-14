'use client';

/**
 * Organization › Features › Files: whether the workspaces of the organization may offer their own
 * files ("<O> access"'s Files feature), and the files given outside a workspace, each workspace's to
 * give. The workspace page's own component, on `org:<id>` (#1913).
 */
import { useParams } from 'next/navigation';
import { ORGANIZATION_PAGE_DESCRIPTIONS } from '@/components/settings/settings-page-descriptions';
import { orgTarget } from '@/lib/access-model/target';
import { WorkspaceFiles } from '@/app/workspace/[workspaceId]/settings/files/workspace-files';
import '@/app/workspace/[workspaceId]/settings/general/general.css';

export default function OrgFilesPage() {
  const orgId = useParams().orgId as string;
  return (
    <div className="workspace-general space-y-6">
      <WorkspaceFiles key={orgId} workspaceId={orgTarget(orgId)} description={ORGANIZATION_PAGE_DESCRIPTIONS.files} />
    </div>
  );
}
