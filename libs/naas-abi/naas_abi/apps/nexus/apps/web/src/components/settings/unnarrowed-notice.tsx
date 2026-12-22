/**
 * What the pages that switch an access policy's items (Access › Modules, Core Services, Features ›
 * Agents, Apps and Orchestrations) say of a policy they cannot switch: one in an older form, no
 * allow-list yet (`allow_list` false: a wildcard ceiling the access migration converts), which
 * narrows nothing, so every item reads as allowed and none is switched; or no access policy at
 * all, said per level.
 */
import { msg, useText, type Message } from '@/i18n/message';
import { Notice } from '@/components/ui/notice';
import { isNewOrganizationsTarget, isOrgTarget, isPlatformTarget } from '@/lib/access-model/target';

/** Why the items of `policy` (its name) are all allowed and read-only. */
export const unnarrowedText = (policy: string | null | undefined): Message =>
  policy
    ? msg('settings.workspace.shared.unnarrowed.named', { policy })
    : msg('settings.workspace.shared.unnarrowed.unnamed');

export function UnnarrowedNotice({ policy }: { policy: string | null | undefined }) {
  const text = useText();
  return (
    <Notice tone="warning">
      <span data-unnarrowed="">{text(unnarrowedText(policy))}</span>
    </Notice>
  );
}

/** A level with no access policy yet: a workspace, an organization, the platform, or the offer new
 *  organizations copy (`lib/access-model/target`). */
export function noAccessPolicyText(target: string | null | undefined): Message {
  if (target && isOrgTarget(target)) return msg('settings.workspace.shared.unnarrowed.noPolicyOrganization');
  if (target && isPlatformTarget(target)) return msg('settings.workspace.shared.unnarrowed.noPolicyPlatform');
  if (target && isNewOrganizationsTarget(target)) return msg('settings.workspace.shared.unnarrowed.noPolicyNewOrganizations');
  return msg('settings.workspace.shared.unnarrowed.noPolicyWorkspace');
}
