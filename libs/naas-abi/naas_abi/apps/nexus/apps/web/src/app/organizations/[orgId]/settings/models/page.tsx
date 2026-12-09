'use client';

/**
 * Organization › Features › Models: the chat models "<O> offer" lets every workspace of the
 * organization use, within what the platform lets it use ("<O> access", whose closures show closed
 * above). The workspace page's own part of the offer, on `org:<id>` (#1913).
 */
import { useParams } from 'next/navigation';
import { orgTarget } from '@/lib/access-model/target';
import { ModelsOffer } from '@/app/workspace/[workspaceId]/settings/models/models-offer';
import '@/app/organizations/[orgId]/settings/users/users.css';

export default function OrgModelsPage() {
  const orgId = useParams().orgId as string;
  return <ModelsOffer key={orgId} target={orgTarget(orgId)} />;
}
