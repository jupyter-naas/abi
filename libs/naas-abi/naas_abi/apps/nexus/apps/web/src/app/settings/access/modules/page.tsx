'use client';

/** Platform settings › Access › Modules: an organization's Modules (its "<O> access"), or those a new
 *  organization starts offering ("Default organization access"), picked atop. */
import { WorkspaceModules } from '@/app/workspace/[workspaceId]/settings/modules/modules';
import { OrganizationOffer } from '../organization-offer';

export default function PlatformModulesPage() {
  return (
    <OrganizationOffer
      newOrganizations
      render={({ target, initialPolicy, onPolicyChange, pickerPrefix }) => (
        <WorkspaceModules workspaceId={target} initialPolicy={initialPolicy}
          onPolicyChange={onPolicyChange}
          pickerPrefix={pickerPrefix}
        />
      )}
    />
  );
}
