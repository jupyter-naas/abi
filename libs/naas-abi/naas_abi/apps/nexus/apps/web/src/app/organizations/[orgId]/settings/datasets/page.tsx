'use client';

/**
 * Organization › Features › Datasets: the dataset namespaces "<O> access" closes for every
 * workspace of the organization; its owners and admins close one, the platform admin also reopens
 * it. The workspace page's own component, on `org:<id>` (#1912).
 */
import { useParams } from 'next/navigation';
import { orgTarget } from '@/lib/access-model/target';
import { DatasetsOffer } from '@/app/workspace/[workspaceId]/settings/datasets/datasets';
import '@/app/organizations/[orgId]/settings/users/users.css';

export default function OrgDatasetsPage() {
  const orgId = useParams().orgId as string;
  return <DatasetsOffer key={orgId} target={orgTarget(orgId)} />;
}
