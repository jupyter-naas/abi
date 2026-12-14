'use client';

/** Platform settings › Access › Modules: an organization's Modules (its "<O> access"), or those a new
 *  organization starts offering ("Default organization access"), picked atop. `?module=`: a page
 *  under Features (Agents, Apps, Orchestrations) linking to a module's row. */
import type { ReactNode } from 'react';
import { useSearchParams } from 'next/navigation';
import { WorkspaceModules } from '@/app/workspace/[workspaceId]/settings/modules/modules';
import { OrganizationOffer } from '../organization-offer';

function Modules({
  target,
  initialPolicy,
  onPolicyChange,
  pickerPrefix,
}: {
  target: string;
  initialPolicy: string | null;
  onPolicyChange: (policyId: string | null) => void;
  pickerPrefix: ReactNode;
}) {
  const moduleRow = useSearchParams().get('module');
  return (
    <WorkspaceModules
      workspaceId={target}
      initialPolicy={initialPolicy}
      onPolicyChange={onPolicyChange}
      pickerPrefix={pickerPrefix}
      initialSearch={moduleRow}
    />
  );
}

export default function PlatformModulesPage() {
  return (
    <OrganizationOffer
      newOrganizations
      render={({ target, initialPolicy, onPolicyChange, pickerPrefix }) => (
        <Modules
          target={target}
          initialPolicy={initialPolicy}
          onPolicyChange={onPolicyChange}
          pickerPrefix={pickerPrefix}
        />
      )}
    />
  );
}
