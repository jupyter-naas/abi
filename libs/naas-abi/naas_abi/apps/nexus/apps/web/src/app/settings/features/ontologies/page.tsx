'use client';

/** Platform settings › Features › Ontologies: the ontology files an organization may let its
 *  workspaces offer (its "<O> access"), or those a new organization starts offering ("Default
 *  organization access"), picked atop (#1913). */
import { OntologiesOffer } from '@/app/workspace/[workspaceId]/settings/ontologies/ontologies-offer';
import { OrganizationOffer } from '../../access/organization-offer';

export default function PlatformOntologiesPage() {
  return (
    <OrganizationOffer
      newOrganizations
      render={({ target, pickerPrefix }) => <OntologiesOffer target={target} pickerPrefix={pickerPrefix} />}
    />
  );
}
