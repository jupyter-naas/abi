/**
 * What the pages that switch an access policy's items (Access › Modules, Core Services, Features ›
 * Agents, Apps and Orchestrations) say of a policy they cannot switch: one in an older form, no
 * allow-list yet (`allow_list` false: a wildcard ceiling the access migration converts), which
 * narrows nothing, so every item reads as allowed and none is switched; or no access policy at
 * all, said per level.
 */
import { Notice } from '@/components/ui/notice';
import { isNewOrganizationsTarget, isOrgTarget, isPlatformTarget } from '@/lib/access-model/target';

/** Why the items of `policy` (its name) are all allowed and read-only. */
export const unnarrowedText = (policy: string | null | undefined) =>
  `${policy || 'This access policy'} does not narrow anything yet: everything is allowed. It is in an older form, so items cannot be switched here.`;

export function UnnarrowedNotice({ policy }: { policy: string | null | undefined }) {
  return (
    <Notice tone="warning">
      <span data-unnarrowed="">{unnarrowedText(policy)}</span>
    </Notice>
  );
}

/** A level with no access policy yet: a workspace, an organization, the platform, or the offer new
 *  organizations copy (`lib/access-model/target`). */
export function noAccessPolicyText(target: string | null | undefined): string {
  if (target && isOrgTarget(target)) return 'This organization has no access policy yet.';
  if (target && isPlatformTarget(target)) return 'The platform has no access policy yet.';
  if (target && isNewOrganizationsTarget(target)) return 'Default organization access is not made yet.';
  return 'This workspace has no access policy yet.';
}
