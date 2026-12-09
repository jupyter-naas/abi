'use client';

/**
 * Organization › Features › Search: the search sources "<O> offer" lets every workspace of the
 * organization offer, within what the platform lets it use ("<O> access", whose closures show
 * closed above). A workspace's own Search adds its topics (#1913).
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
