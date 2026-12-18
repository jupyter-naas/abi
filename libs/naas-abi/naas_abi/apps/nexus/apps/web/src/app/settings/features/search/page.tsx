'use client';

/** Platform settings › Features › Search: the search sources an organization may let its workspaces
 *  offer (its "<O> access"), or those a new organization starts offering ("Default organization
 *  access"), picked atop (#1913). */
import { SearchSourcesOffer } from '@/app/workspace/[workspaceId]/settings/search/search-sources-offer';
import { OrganizationOffer } from '../../access/organization-offer';

export default function PlatformSearchPage() {
  return (
    <OrganizationOffer
      newOrganizations
      render={({ target, pickerPrefix }) => <SearchSourcesOffer target={target} pickerPrefix={pickerPrefix} />}
    />
  );
}
