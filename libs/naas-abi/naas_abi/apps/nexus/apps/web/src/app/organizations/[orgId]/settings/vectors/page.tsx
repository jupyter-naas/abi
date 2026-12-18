'use client';

/**
 * Organization › Features › Vectors: the vector collections "<O> access" closes for every
 * workspace of the organization; its owners and admins close one, the platform admin also reopens
 * it. The workspace page's own component, on `org:<id>` (#1912).
 */
import { useParams } from 'next/navigation';
import { orgTarget } from '@/lib/access-model/target';
import { VectorsOffer } from '@/app/workspace/[workspaceId]/settings/vectors/vectors-offer';
import '@/app/organizations/[orgId]/settings/users/users.css';

export default function OrgVectorsPage() {
  const orgId = useParams().orgId as string;
  return <VectorsOffer key={orgId} target={orgTarget(orgId)} />;
}
