'use client';

/**
 * Organization › Features › Datasets: the dataset namespaces "<O> offer" closes for every workspace
 * of the organization, within what the platform lets it use ("<O> access", whose closures show
 * closed above). The workspace page's own component, on `org:<id>` (#1912).
 */
import { useParams } from 'next/navigation';
import { orgTarget } from '@/lib/access-model/target';
import { DatasetsOffer } from '@/app/workspace/[workspaceId]/settings/datasets/datasets';
import '@/app/organizations/[orgId]/settings/users/users.css';

export default function OrgDatasetsPage() {
  const orgId = useParams().orgId as string;
  return <DatasetsOffer key={orgId} target={orgTarget(orgId)} />;
}
