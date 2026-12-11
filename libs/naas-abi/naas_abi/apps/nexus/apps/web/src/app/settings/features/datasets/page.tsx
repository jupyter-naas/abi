'use client';

/** Platform settings › Features › Datasets: the dataset namespaces an organization closes for its
 *  workspaces (its "<O> access"), or those a new organization starts closing ("Default organization
 *  access"), picked atop. */
import { DatasetsOffer } from '@/app/workspace/[workspaceId]/settings/datasets/datasets';
import { OrganizationOffer } from '../../access/organization-offer';

export default function PlatformDatasetsPage() {
  return (
    <OrganizationOffer
      newOrganizations
      render={({ target, pickerPrefix }) => <DatasetsOffer target={target} pickerPrefix={pickerPrefix} />}
    />
  );
}
