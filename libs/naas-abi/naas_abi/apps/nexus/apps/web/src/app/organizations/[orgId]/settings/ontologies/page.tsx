'use client';

/**
 * Organization › Features › Ontologies: the ontology files "<O> offer" lets every workspace of the
 * organization offer, every one or those named, within what the platform lets it use ("<O>
 * access", whose closures show closed above) (#1913).
 */
import { useParams } from 'next/navigation';
import { orgTarget } from '@/lib/access-model/target';
import { OntologiesOffer } from '@/app/workspace/[workspaceId]/settings/ontologies/ontologies-offer';
// The notes of a row.
import '@/app/workspace/[workspaceId]/settings/general/general.css';
// The table of Settings › Users: columns that sort and filter.
import '@/app/organizations/[orgId]/settings/users/users.css';

export default function OrgOntologiesPage() {
  const orgId = useParams().orgId as string;
  return <OntologiesOffer key={orgId} target={orgTarget(orgId)} />;
}
