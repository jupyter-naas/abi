import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import type { AccessView } from '@/lib/iam-admin/types';
import type { AccessLevel } from './access-scope';
import type { AccessPage } from './access-paths';

export type AccessSection = AccessPage;

/**
 * Each Access page opens with the action that lists what it shows, as `GET /access?scope=`
 * answers it (any of ``needs``); the API refuses the page's calls otherwise. Policies open to
 * whoever may create one too (they build it without the list), and to whoever may list the
 * attachments (they see the policies held here and who holds each: rights come from
 * policies). Nothing here depends on the level: the API answers the platform-only actions
 * (service accounts, approvals, the simulator) false at an org or a workspace. The audit is
 * Activity's Administration filter (`/settings/activity?view=events&scope=admin`, #1862).
 */
export const ACCESS_SECTIONS: { id: AccessSection; label: string; needs: string[] }[] = [
  // Groups first: a person's access is the groups they are in (their workspaces, their level);
  // the policies are what each group holds.
  { id: 'groups', label: 'Groups', needs: ['iam:ListGroups'] },
  { id: 'policies', label: 'Policies', needs: ['iam:ListPolicies', 'iam:CreatePolicy', 'iam:ListAttachments'] },
  { id: 'service-accounts', label: 'Service accounts', needs: ['iam:ListPrincipals'] },
  { id: 'approvals', label: 'Module approvals', needs: ['iam:ListManifests'] },
  { id: 'simulator', label: 'Simulator', needs: ['iam:Explain'] },
];

const SECTION_KEYS: Record<AccessSection, 'groups' | 'policies' | 'serviceAccounts' | 'approvals' | 'simulator'> = {
  groups: 'groups',
  policies: 'policies',
  'service-accounts': 'serviceAccounts',
  approvals: 'approvals',
  simulator: 'simulator',
};

/** A page's name in the page's language (`access.sections`): page titles and the Access page.
 *  ``label`` above stays for the platform settings menu (`app/settings/lib/nav.ts`) until it
 *  reads this. */
export function useAccessSectionLabel(): (id: AccessSection) => string {
  const t = useTranslations('access.sections');
  return useMemo(() => (id: AccessSection) => t(SECTION_KEYS[id]), [t]);
}

/** A page's id as a key of the catalog (`access.sections.<key>`). */
export function accessSectionKey(id: AccessSection) {
  return SECTION_KEYS[id];
}

/** The pages of each level's Access: an organization and a workspace have Groups and Policies. */
export const LEVEL_SECTIONS: Record<AccessLevel, readonly AccessSection[]> = {
  platform: ACCESS_SECTIONS.map((s) => s.id),
  organization: ['groups', 'policies'],
  workspace: ['groups', 'policies'],
};

export function canDo(access: AccessView | null, action: string): boolean {
  return access?.actions[action] === true;
}

export function accessSection(id: AccessSection) {
  return ACCESS_SECTIONS.find((s) => s.id === id) ?? ACCESS_SECTIONS[0];
}

/** Whether ``access`` opens the page: any of its actions. */
export function opensSection(access: AccessView | null, id: AccessSection): boolean {
  return accessSection(id).needs.some((action) => canDo(access, action));
}

/** The pages of ``level`` the caller may open, in order. */
export function visibleSections(access: AccessView | null, level: AccessLevel = 'platform') {
  return ACCESS_SECTIONS.filter((s) => LEVEL_SECTIONS[level].includes(s.id) && opensSection(access, s.id));
}

/** Whether the caller would see a page of ``level``'s Access: the settings menus show the
 *  level's Access on exactly that, so the menu and the pages never disagree. */
export function opensAccess(access: AccessView | null, level: AccessLevel): boolean {
  return visibleSections(access, level).length > 0;
}
