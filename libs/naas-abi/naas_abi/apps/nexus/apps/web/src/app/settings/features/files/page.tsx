'use client';

/** Platform settings › Features › Files: whether the workspaces of an organization may offer their
 *  own files (its "<O> access"), or of a new organization ("Default organization access"), picked
 *  atop; the files given outside a workspace are each workspace's to give (#1913). */
import { PLATFORM_PAGE_DESCRIPTIONS } from '@/components/settings/settings-page-descriptions';
import { WorkspaceFiles } from '@/app/workspace/[workspaceId]/settings/files/workspace-files';
import { OrganizationOffer } from '../../access/organization-offer';

export default function PlatformFilesPage() {
  return (
    <OrganizationOffer
      newOrganizations
      render={({ target, pickerPrefix }) => (
        <div className="workspace-general space-y-6">
          <WorkspaceFiles
            workspaceId={target}
            pickerPrefix={pickerPrefix}
            description={PLATFORM_PAGE_DESCRIPTIONS['features-files']}
          />
        </div>
      )}
    />
  );
}
