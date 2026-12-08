'use client';

/**
 * Organization › Features › Vectors: the vector collections "<O> offer" closes for every workspace
 * of the organization, within what the platform lets it use ("<O> access", whose closures show
 * closed above). The workspace page's own component, on `org:<id>` (#1912).
 */
import { useParams } from 'next/navigation';
import { orgTarget } from '@/lib/access-model/target';
import { VectorsOffer } from '@/app/workspace/[workspaceId]/settings/vectors/vectors-offer';
import '@/app/organizations/[orgId]/settings/users/users.css';

export default function OrgVectorsPage() {
  const orgId = useParams().orgId as string;
  return <VectorsOffer key={orgId} target={orgTarget(orgId)} />;
}
