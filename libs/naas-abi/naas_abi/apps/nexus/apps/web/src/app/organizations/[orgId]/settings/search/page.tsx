'use client';

/**
 * Organization › Features › Search: the search sources "<O> access" lets every workspace of the
 * organization offer; its owners and admins narrow it, the platform admin also widens it. A
 * workspace's own Search adds its topics (#1913).
 */
import { useParams } from 'next/navigation';
import { orgTarget } from '@/lib/access-model/target';
import { SearchSourcesOffer } from '@/app/workspace/[workspaceId]/settings/search/search-sources-offer';
// The notes of a row.
import '@/app/workspace/[workspaceId]/settings/general/general.css';
// The table of Settings › Users: columns that sort and filter.
import '@/app/organizations/[orgId]/settings/users/users.css';

export default function OrgSearchPage() {
  const orgId = useParams().orgId as string;
  return <SearchSourcesOffer key={orgId} target={orgTarget(orgId)} />;
}
