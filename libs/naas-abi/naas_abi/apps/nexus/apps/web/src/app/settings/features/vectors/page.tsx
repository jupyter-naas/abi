'use client';

/** Platform settings › Features › Vectors: the vector collections an organization closes for its
 *  workspaces (its "<O> access"), or those a new organization starts closing ("Default organization
 *  access"), picked atop. */
import { VectorsOffer } from '@/app/workspace/[workspaceId]/settings/vectors/vectors-offer';
import { OrganizationOffer } from '../../access/organization-offer';

export default function PlatformVectorsPage() {
  return (
    <OrganizationOffer
      newOrganizations
      render={({ target, pickerPrefix }) => <VectorsOffer target={target} pickerPrefix={pickerPrefix} />}
    />
  );
}
