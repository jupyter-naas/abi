import {
  BarChart3,
  Bot,
  BrainCircuit,
  Globe,
  SlidersHorizontal,
  Cpu,
  KeyRound,
  Users,
  Group,
  Network,
  Zap,
  Search,
  Map,
  LayoutGrid,
  Files,
  type LucideIcon,
  Package,
  Database,
  ServerCog,
  GraphStar,
  ShieldCheck,
} from 'lucide-react';
import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { opensSection, type AccessSection } from '@/components/access/access-sections';
import type { AccessView } from '@/lib/iam-admin/types';
import type { ResourceKind, WorkspaceResources } from '@/lib/workspace-resources';
import { VectorsIcon } from '@/components/vectors/vectors-icon';

/** A page of the Workspace level: its name is `shell.settingsNav.items.<id>`. */
export type WorkspaceSettingsPageId =
  | 'general' | 'users' | 'groups' | 'analytics'
  | 'policies' | 'features' | 'coreServices' | 'modules' | 'sandboxPolicy'
  | 'agents' | 'apps' | 'datasets' | 'orchestrations' | 'files' | 'graphs' | 'maps' | 'models'
  | 'ontologies' | 'search' | 'skills' | 'vectors';

/** A group of the Workspace level: its heading is `shell.settingsNav.groups.<id>`. */
export type WorkspaceSettingsGroupId = 'general' | 'access' | 'features';

export type SettingsNavItem = {
  id: WorkspaceSettingsPageId;
  href: string;
  icon: LucideIcon;
  /** The Nexus feature the page manages: shown only when the caller holds it here. */
  feature?: string;
  /** The module resources the page lists: shown only when the caller may use one of them. */
  kinds?: ResourceKind[];
  /** An Access page (``AccessSection``): shown to whoever IAM lets open it in the workspace
   *  (`GET /access`, `ACCESS_SECTIONS`), whatever their role. `analytics`: shown to whoever
   *  may read the workspace's analytics (`GET /api/workspaces/{id}/analytics/access`
   *  answers `can_read`). */
  needs?: AccessSection | 'analytics';
};

export type SettingsNavGroup = {
  id: WorkspaceSettingsGroupId;
  items: SettingsNavItem[];
};

/** A group with its heading and its pages' names in the page's language (`labelSettingsGroups`). */
export type LabeledSettingsNavGroup = Omit<SettingsNavGroup, 'items'> & {
  label: string;
  items: (SettingsNavItem & { label: string })[];
};

/** In a component: the names of the Workspace level's groups and pages. */
export function useWorkspaceSettingsText() {
  const t = useTranslations('shell.settingsNav');
  return useMemo(
    () => ({
      group: (id: WorkspaceSettingsGroupId) => t(`groups.${id}`),
      item: (id: WorkspaceSettingsPageId) => t(`items.${id}`),
    }),
    [t],
  );
}

/** The groups with their names, for the settings column (`settingsLevels`). */
export function labelSettingsGroups(
  groups: SettingsNavGroup[],
  text: ReturnType<typeof useWorkspaceSettingsText>,
): LabeledSettingsNavGroup[] {
  return groups.map((group) => ({
    ...group,
    label: text.group(group.id),
    items: group.items.map((item) => ({ ...item, label: text.item(item.id) })),
  }));
}

/**
 * The Workspace level of Settings (`settingsLevels`), and the default landing of
 * /workspace/[id]/settings. Account, Organization and Platform are the other levels, at
 * their own routes; a page belongs to one level only.
 *
 * The Features group is what the caller may use here: an entry whose feature
 * they do not hold, or whose module resources they may use none of, is hidden
 * (`visibleSettingsGroups`), and its page says so.
 */
// The Features group wears the sidebar's icons (`sidebar/index.tsx`) where the sidebar has the page.
export const SETTINGS_GROUPS: SettingsNavGroup[] = [
  {
    id: 'general',
    items: [
      { id: 'general', href: '/settings/general', icon: Globe }, // the Organization's and Platform's icon
      { id: 'users', href: '/settings/users', icon: Users },
      // Groups of people sit with the people; still a page of Access for whoever IAM lets open it.
      { id: 'groups', href: '/settings/groups', icon: Group, needs: 'groups' },
      { id: 'analytics', href: '/settings/analytics', icon: BarChart3, needs: 'analytics' },
    ],
  },
  {
    id: 'access',
    items: [
      // The policies first: the pages below edit one of them.
      { id: 'policies', href: '/settings/policies', icon: KeyRound, needs: 'policies' },
      // The workspace's offer ("<W> access"): which features and which modules it offers; the
      // pages under Features then show what is offered.
      { id: 'features', href: '/settings/features', icon: SlidersHorizontal },
      // How far people go with each core service of the engine (graphs, files, vectors...).
      { id: 'coreServices', href: '/settings/core-services', icon: ServerCog },
      { id: 'modules', href: '/settings/modules', icon: Package },
      // The hosts the agents' sandboxes may reach, and their access requests: with agent
      // sessions only. The "Needs you" item of an access request links here.
      { id: 'sandboxPolicy', href: '/settings/sandbox-policy', icon: ShieldCheck, feature: 'agent_session' },
    ],
  },
  {
    id: 'features',
    items: [
      // Agents the workspace builds itself (a model and a prompt) need no module.
      { id: 'agents', href: '/settings/agents', icon: Bot, feature: 'agents' },
      { id: 'apps', href: '/settings/apps', icon: LayoutGrid, feature: 'apps', kinds: ['apps'] },
      // The dataset namespaces the workspace uses (its offer closes the others).
      { id: 'datasets', href: '/settings/datasets', icon: Database, feature: 'datasets' },
      // The jobs, workflows and pipelines it shows in Orchestrations, of the modules it offers.
      {
        id: 'orchestrations',
        href: '/settings/orchestrations',
        icon: Network,
        feature: 'orchestrations',
        kinds: ['workflows', 'pipelines', 'jobs'],
      },
      // Every kind of files: shown even when Workspace Files is off, which is turned on here.
      { id: 'files', href: '/settings/files', icon: Files },
      { id: 'graphs', href: '/settings/graphs', icon: GraphStar, feature: 'graph' },
      { id: 'maps', href: '/settings/maps', icon: Map, feature: 'maps' },
      // The chat's models: gone with the chat (Access None).
      { id: 'models', href: '/settings/models', icon: Cpu, feature: 'chat' },
      { id: 'ontologies', href: '/settings/ontologies', icon: BrainCircuit, feature: 'ontology' },
      { id: 'search', href: '/settings/search', icon: Search, feature: 'search' },
      { id: 'skills', href: '/settings/skills', icon: Zap, feature: 'skills' },
      // The vector collections of no workspace it uses (its offer closes the others; its own stay).
      { id: 'vectors', href: '/settings/vectors', icon: VectorsIcon, feature: 'vectors' },
    ],
  },
];

/** The organization a workspace's IAM scope names: its own, or null for a personal workspace
 *  (in no organization: `abi:nexus:workspace/<ws>`). */
export function workspaceOrganization(workspace: { organizationId?: string } | null | undefined): string | null {
  return workspace?.organizationId || null;
}

/** First settings item, used as the default landing for /settings. */
export const DEFAULT_SETTINGS_PATH = SETTINGS_GROUPS[0].items[0].href;

/** Policies, the page whoever holds only `iam:` rights in a workspace opens first. */
export const POLICIES_SETTINGS_PATH = '/settings/policies';

/** A person's page under Users (`/settings/users/<IAM id>`). */
const PERSON_PAGE = /\/settings\/users\/[^/?#]+/;

/**
 * Whether the workspace has what an entry manages. With the workspace's resources
 * unknown (still loading, or the caller may not read them), the caller's own
 * feature flags decide the feature, and module resources are assumed; so are those
 * of a kind whose source did not answer (`unavailable`).
 */
export function settingsItemShown(
  item: SettingsNavItem,
  resources: WorkspaceResources | null,
  flags?: Partial<Record<string, boolean>>
): boolean {
  if (resources) {
    if (item.feature && !resources.features.includes(item.feature)) return false;
    if (item.kinds) {
      // A kind whose source did not answer may have items: never hidden for it.
      const unknown = item.kinds.some((kind) => resources.unavailable?.includes(kind));
      if (!unknown && !item.kinds.some((kind) => (resources.totals[kind] ?? 0) > 0)) return false;
    }
    return true;
  }
  if (item.feature && flags && flags[item.feature] === false) return false;
  return true;
}

/** Whether the caller may open an entry: what it `needs` (an entry that needs nothing: yes).
 *  ``roleOpens``: the role already brings these pages, so Analytics and Access stay listed
 *  until their own read has answered (``accessKnown`` / ``analyticsKnown``). */
export function settingsItemNeedsMet(
  item: SettingsNavItem,
  {
    access = null,
    readsAnalytics = false,
    roleOpens = false,
    accessKnown = true,
    analyticsKnown = true,
  }: {
    access?: AccessView | null;
    readsAnalytics?: boolean;
    roleOpens?: boolean;
    accessKnown?: boolean;
    analyticsKnown?: boolean;
  } = {}
): boolean {
  if (!item.needs) return true;
  if (item.needs === 'analytics') return readsAnalytics || (roleOpens && !analyticsKnown);
  return opensSection(access, item.needs) || (roleOpens && !accessKnown);
}

/**
 * The groups with only the entries the workspace has, and the ones the caller may open: a page
 * of Access only for whoever IAM lets open it there (``access``, `GET /access`), Analytics only
 * for whoever may read the workspace's analytics (``readsAnalytics``). An empty group is left out.
 */
export function visibleSettingsGroups(
  resources: WorkspaceResources | null,
  flags?: Partial<Record<string, boolean>>,
  groups: SettingsNavGroup[] = SETTINGS_GROUPS,
  held: {
    access?: AccessView | null;
    readsAnalytics?: boolean;
    roleOpens?: boolean;
    accessKnown?: boolean;
    analyticsKnown?: boolean;
  } = {}
): SettingsNavGroup[] {
  return groups
    .map((group) => ({
      ...group,
      items: group.items.filter(
        (item) => settingsItemNeedsMet(item, held) && settingsItemShown(item, resources, flags)
      ),
    }))
    .filter((group) => group.items.length > 0);
}

/** The pages of Access the caller opens in the workspace, in order. */
export function accessSettingsItems(access: AccessView | null, groups: SettingsNavGroup[] = SETTINGS_GROUPS): SettingsNavItem[] {
  return groups
    .flatMap((group) => group.items)
    .filter((item) => !!item.needs && item.needs !== 'analytics' && opensSection(access, item.needs));
}

/**
 * Whether a workspace's settings open for the caller, the rule the dock, the mobile sheet and
 * the settings pages share: `all` when their role there brings the settings
 * (`settings.workspace`, its owners and admins), `iam` when it does not but IAM shows them a
 * page of Access there (those pages alone, and a member's page from them), `none` otherwise
 * (no page: they say so), `unknown` until the access is read.
 */
export type WorkspaceSettingsAccess = 'all' | 'iam' | 'none' | 'unknown';

export function workspaceSettingsAccess({
  settingsByRole,
  holdsIam,
  accessSettled,
}: {
  settingsByRole: boolean;
  holdsIam: boolean;
  accessSettled: boolean;
}): WorkspaceSettingsAccess {
  if (settingsByRole) return 'all';
  if (!accessSettled) return 'unknown';
  return holdsIam ? 'iam' : 'none';
}

/** Whether the settings page at `path` opens under `access`: null while unknown. For an `iam`
 *  holder, the pages of Access IAM lets them open (``iam``, its answer there) and a member's
 *  page, which shows what that person holds. */
export function settingsPageOpens(
  access: WorkspaceSettingsAccess,
  path: string,
  groups: SettingsNavGroup[] = SETTINGS_GROUPS,
  iam: AccessView | null = null
): boolean | null {
  if (access === 'unknown') return null;
  if (access === 'all') return true;
  if (access === 'none') return false;
  if (PERSON_PAGE.test(path)) return true;
  // An Access page opens to an iam: holder; Analytics is a settings page of the role's.
  const needs = settingsItemFor(path, groups)?.needs;
  return !!needs && needs !== 'analytics' && opensSection(iam, needs);
}

/** Where the settings land for `access`: General, or for an `iam:` holder the first page of
 *  Access they hold (Policies while that is not known). */
export function settingsLandingPath(access: WorkspaceSettingsAccess, iam: AccessView | null = null): string {
  if (access !== 'iam') return DEFAULT_SETTINGS_PATH;
  return accessSettingsItems(iam)[0]?.href ?? POLICIES_SETTINGS_PATH;
}

/** The entry a settings path belongs to (`/settings/apps/...` is Apps), if any. */
export function settingsItemFor(
  path: string,
  groups: SettingsNavGroup[] = SETTINGS_GROUPS
): SettingsNavItem | undefined {
  const at = path.indexOf('/settings/');
  if (at < 0) return undefined;
  const rest = path.slice(at);
  return groups
    .flatMap((group) => group.items)
    .find((item) => rest === item.href || rest.startsWith(`${item.href}/`));
}
