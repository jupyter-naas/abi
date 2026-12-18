'use client';

/**
 * Organization › Features › Models: the chat models "<O> access" lets every workspace of the
 * organization use; its owners and admins narrow it, the platform admin also widens it. The
 * workspace page's own part of the offer, on `org:<id>` (#1913).
 */
import { useParams } from 'next/navigation';
import { orgTarget } from '@/lib/access-model/target';
import { ModelsOffer } from '@/app/workspace/[workspaceId]/settings/models/models-offer';
import '@/app/organizations/[orgId]/settings/users/users.css';

export default function OrgModelsPage() {
  const orgId = useParams().orgId as string;
  return <ModelsOffer key={orgId} target={orgTarget(orgId)} />;
}
