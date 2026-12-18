'use client';

/** Platform settings › Features › Models: the chat models an organization may let its workspaces use
 *  (its "<O> access"), or those a new organization starts offering ("Default organization access"),
 *  picked atop (#1913). */
import { ModelsOffer } from '@/app/workspace/[workspaceId]/settings/models/models-offer';
import { OrganizationOffer } from '../../access/organization-offer';

export default function PlatformModelsPage() {
  return (
    <OrganizationOffer
      newOrganizations
      render={({ target, pickerPrefix }) => <ModelsOffer target={target} pickerPrefix={pickerPrefix} />}
    />
  );
}
