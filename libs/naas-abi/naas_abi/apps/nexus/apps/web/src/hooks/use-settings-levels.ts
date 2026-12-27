'use client';

import { useMemo } from 'react';
import { usePathname } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { accountSettingsNav } from '@/app/account/lib/nav';
import {
  isOrgAdminRole,
  orgSettingsNavForRole,
  useOrgSettingsNavLabel,
  type OrgSettingsNavItem,
} from '@/app/organizations/[orgId]/settings/lib/nav';
import { visiblePlatformSettingsGroups } from '@/app/settings/lib/nav';
import { usePlatformSettingsNavText } from '@/app/settings/lib/nav-text';
import { organizationContainer, workspaceContainer } from '@/components/access/access-scope';
import {
  currentSettingsLevel,
  settingsLevels,
  settingsTabs,
  type SettingsLevel,
  type SettingsTab,
} from '@/components/settings/settings-levels';
import {
  SETTINGS_GROUPS,
  accessSettingsItems,
  labelSettingsGroups,
  useWorkspaceSettingsText,
  visibleSettingsGroups,
  workspaceOrganization,
} from '@/components/shell/settings-nav';
import { useAnalyticsAccess } from '@/hooks/use-analytics-access';
import { useLoginsOffered } from '@/hooks/use-logins-offered';
import { useMachinesOffered } from '@/hooks/use-machines-offered';
import { useOpenableOrganizations } from '@/hooks/use-openable-organizations';
import { useSandboxPolicyOffered } from '@/hooks/use-sandbox-policy-offered';
import { usePlatformSettingsAccess } from '@/hooks/use-platform-settings-access';
import { useWorkspaceResourcesStore } from '@/hooks/use-workspace-resources';
import { useWorkspaceSettingsAccess } from '@/hooks/use-workspace-settings-access';
import { useIamAccess } from '@/lib/iam-admin/use-access';
import { settingsLevelReturnPath } from '@/lib/settings-scope-path';
import { selectNotificationsOn, useNotificationsStore } from '@/stores/notifications';
import { useWorkspaceStore } from '@/stores/workspace';

type PageOrganization = { id: string; items: OrgSettingsNavItem[] };

/**
 * The levels of Settings the caller may open (`settingsLevels`), each read with the rule
 * its own pages apply. ``organization``: the one an organization's settings page has
 * already read (its role there, its IAM access), which wins over the current workspace's.
 *
 * ``pagesReady``: the tabs' permission reads have answered (the organization list and the
 * platform's access). A settings page waits for it, so its own data does not queue in
 * front of the tabs.
 */
export function useSettingsLevels({ organization }: { organization?: PageOrganization } = {}): {
  levels: SettingsLevel[];
  pagesReady: boolean;
} {
  const tAccount = useTranslations('shell.accountNav');
  const orgLabel = useOrgSettingsNavLabel();
  const workspaceText = useWorkspaceSettingsText();
  const platformText = usePlatformSettingsNavText();
  const workspace = useWorkspaceStore((s) => s.workspaces.find((w) => w.id === s.currentWorkspaceId));
  const flags = workspace?.featureFlags;
  const workspaceAccess = useWorkspaceSettingsAccess();
  const { status: orgsStatus, orgs } = useOpenableOrganizations();
  const { status: platformStatus, actions } = usePlatformSettingsAccess();
  // The tab list is the roles and these two reads. Resources, analytics and the access
  // pages' actions start once the tabs can paint.
  const pagesReady = orgsStatus !== 'checking' && platformStatus !== 'checking';
  // Account › Notifications is listed when the platform offers notifications.
  const notificationsOn = useNotificationsStore(selectNotificationsOn);
  // Account › Machines, when the platform offers agent sessions.
  const machinesOn = useMachinesOffered();
  const loginsOn = useLoginsOffered();
  // Resources are the open page's data. The column reads them when that page has, and
  // does not ask on its own: that read is what was queueing Analytics and Access.
  const resources = useWorkspaceResourcesStore((s) =>
    workspace ? (s.byWorkspace[workspace.id]?.resources ?? null) : null
  );
  const roleOpens = workspaceAccess === 'all';
  const askWorkspaceIam = pagesReady && !!workspace;
  // Each page of Access is shown to whoever IAM lets open it in the workspace.
  const { access: workspaceIam, loading: workspaceIamLoading } = useIamAccess(
    workspace ? workspaceContainer(workspaceOrganization(workspace), workspace.id) : undefined,
    undefined,
    { skip: !askWorkspaceIam }
  );
  // Analytics is listed to whoever may read the level's analytics, as each layout's own nav.
  // The role lists it until this answers.
  const workspaceAnalyticsScope =
    askWorkspaceIam && workspace ? { kind: 'workspace' as const, workspaceId: workspace.id } : null;
  const workspaceAnalyticsEntry = useAnalyticsAccess(workspaceAnalyticsScope);
  const workspaceAnalytics = workspaceAnalyticsEntry.access?.can_read === true;
  const workspaceAnalyticsKnown = !!workspaceAnalyticsScope && workspaceAnalyticsEntry.status !== 'checking';

  const workspaceOrgId = workspace?.organizationId;
  const activeId =
    organization?.id ??
    (workspaceOrgId && orgs.some((o) => o.id === workspaceOrgId) ? workspaceOrgId : null) ??
    (orgs.length === 1 ? orgs[0].id : null);
  const listed = orgs.find((o) => o.id === activeId);
  const askOrgIam = pagesReady && !!activeId && !organization;
  const { access: orgIam, loading: orgIamLoading } = useIamAccess(
    activeId && !organization ? organizationContainer(activeId) : undefined,
    undefined,
    { skip: !askOrgIam }
  );
  const orgAnalyticsScope = askOrgIam && activeId ? { kind: 'organization' as const, orgId: activeId } : null;
  const orgAnalyticsEntry = useAnalyticsAccess(orgAnalyticsScope);
  const orgAnalytics = orgAnalyticsEntry.access?.can_read === true;
  // Access › Sandbox policy, for its owners and admins when it offers agent sessions.
  const sandboxPolicyOffered = useSandboxPolicyOffered(
    activeId,
    pagesReady && !organization && isOrgAdminRole(listed?.role)
  );
  const orgAnalyticsKnown = !!orgAnalyticsScope && orgAnalyticsEntry.status !== 'checking';

  const levels = useMemo(() => {
    let workspaceGroups = null;
    if (workspace && workspaceAccess === 'all') {
      workspaceGroups = visibleSettingsGroups(resources, flags, SETTINGS_GROUPS, {
        access: workspaceIam,
        readsAnalytics: workspaceAnalytics,
        roleOpens,
        accessKnown: askWorkspaceIam && !workspaceIamLoading,
        analyticsKnown: workspaceAnalyticsKnown,
      });
    } else if (workspace && workspaceAccess === 'iam') {
      const held = accessSettingsItems(workspaceIam);
      workspaceGroups = SETTINGS_GROUPS.map((group) => ({
        ...group,
        items: group.items.filter(
          (item) => held.includes(item) || (item.needs === 'analytics' && workspaceAnalytics)
        ),
      }));
    }
    const organizationItems =
      organization?.items ??
      (listed
        ? orgSettingsNavForRole(listed.role, {
            label: orgLabel,
            access: orgIam,
            readsAnalytics: orgAnalytics,
            accessKnown: askOrgIam && !orgIamLoading,
            analyticsKnown: orgAnalyticsKnown,
            offered: { agent_session: sandboxPolicyOffered },
          })
        : []);
    return settingsLevels({
      account: accountSettingsNav((id) => tAccount(id), {
        notifications: notificationsOn,
        machines: machinesOn,
        logins: loginsOn,
      }),
      workspace:
        workspace && workspaceGroups
          ? { id: workspace.id, name: workspace.name, groups: labelSettingsGroups(workspaceGroups, workspaceText) }
          : null,
      organization: activeId
        ? { id: activeId, name: listed?.name ?? activeId, items: organizationItems, current: activeId === workspaceOrgId }
        : null,
      otherOrganizations: orgs.filter((o) => o.id !== activeId).map((o) => ({ id: o.id, name: o.name })),
      platform: platformStatus === 'ready' ? visiblePlatformSettingsGroups(actions, platformText) : [],
    });
  }, [
    workspace,
    workspaceAccess,
    resources,
    flags,
    workspaceIam,
    workspaceIamLoading,
    workspaceAnalytics,
    workspaceAnalyticsKnown,
    roleOpens,
    organization,
    listed,
    orgIam,
    orgIamLoading,
    orgAnalytics,
    orgAnalyticsKnown,
    sandboxPolicyOffered,
    activeId,
    workspaceOrgId,
    orgs,
    platformStatus,
    actions,
    notificationsOn,
    machinesOn,
    loginsOn,
    tAccount,
    orgLabel,
    workspaceText,
    platformText,
  ]);
  return { levels, pagesReady };
}

/**
 * A Settings layout's levels: the tabs of its header (`settingsTabs`) and the level its
 * column lists, the page's.
 */
export function useSettingsTabs({
  organization,
}: {
  organization?: PageOrganization;
} = {}): { tabs: SettingsTab[]; level: SettingsLevel | null; pagesReady: boolean } {
  const pathname = usePathname() ?? '';
  const { levels, pagesReady } = useSettingsLevels({ organization });
  const view = useMemo(
    () => ({
      tabs: settingsTabs(levels, pathname, { lastVisited: settingsLevelReturnPath }),
      level: currentSettingsLevel(levels, pathname),
      pagesReady,
    }),
    [levels, pathname, pagesReady]
  );
  return view;
}
