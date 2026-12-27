import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import type { LucideIcon } from 'lucide-react';
import {
  ServerCog,
  BarChart3,
  Paintbrush,
  Users,
  Group,
  Globe,
  FolderKanban,
  CreditCard,
  KeyRound,
  Server,
  Boxes,
  SlidersHorizontal,
  Package,
  ShieldCheck,
  Database,
  Cpu,
  Files,
  BrainCircuit,
  Search,
  GraphStar,
  Bot,
  LayoutGrid,
  Network,
} from 'lucide-react';
import { VectorsIcon } from '@/components/vectors/vectors-icon';
import { opensSection, type AccessSection } from '@/components/access/access-sections';
import type { AccessView } from '@/lib/iam-admin/types';

export type OrgSettingsNavItem = {
  slug: string;
  label: string;
  icon: LucideIcon;
  adminOnly?: boolean;
  /** An Access page (``AccessSection``): shown to whoever IAM lets open it at the
   *  organization (`ACCESS_SECTIONS`), whatever their role. `analytics`: shown to whoever may
   *  read the organization's analytics (`GET /api/organizations/{id}/analytics/access`
   *  answers `can_read`). */
  needs?: AccessSection | 'analytics';
  /** The heading it sits under, after the organization's own pages: Access (what its workspaces
   *  may offer), then Features (the detail of a feature: its namespaces, its collections). */
  group?: 'Access' | 'Features';
  /** The feature the page manages: shown only once the organization is known to offer it
   *  (``offered``). */
  feature?: string;
  /** Kept for deep-link labels; omitted from the settings sidebar. */
  hidden?: boolean;
};

/** A section of Organization settings, its name `settings.organization.nav.sections.<slug>`. */
export type OrgSettingsSection = Omit<OrgSettingsNavItem, 'slug' | 'label'> & { slug: OrgSettingsSlug };

export type OrgSettingsSlug =
  | 'general'
  | 'branding'
  | 'workspaces'
  | 'users'
  | 'groups'
  | 'analytics'
  | 'knowledge-graph'
  | 'policies'
  | 'features'
  | 'core-services'
  | 'modules'
  | 'sandbox-policy'
  | 'agents'
  | 'apps'
  | 'datasets'
  | 'files'
  | 'models'
  | 'ontologies'
  | 'orchestrations'
  | 'search'
  | 'vectors'
  | 'domains'
  | 'servers'
  | 'services'
  | 'billing';

/** A section's name in the page's language (`useOrgSettingsNavLabel`). */
export type OrgSettingsNavLabel = (slug: OrgSettingsSlug) => string;

/** The sections' names, from `settings.organization.nav.sections` (memoized). */
export function useOrgSettingsNavLabel(): OrgSettingsNavLabel {
  const t = useTranslations('settings.organization.nav.sections');
  return useMemo(() => (slug: OrgSettingsSlug) => t(slug), [t]);
}

export const orgSettingsNav: readonly OrgSettingsSection[] = [
  { slug: 'general', icon: Globe }, // Platform › General's icon
  { slug: 'branding', icon: Paintbrush, adminOnly: true },
  { slug: 'workspaces', icon: FolderKanban },
  { slug: 'users', icon: Users, adminOnly: true },
  // IAM decides (the access of the organization's scope), not the membership role. Groups of
  // people sit with the people, outside the Access heading.
  { slug: 'groups', icon: Group, needs: 'groups' },
  // The API decides (`ReadOrganizationAnalytics`, its owners and admins by default).
  { slug: 'analytics', icon: BarChart3, needs: 'analytics' },
  // The organization's own graph (#2235), read only: what it is made of.
  { slug: 'knowledge-graph', icon: GraphStar, adminOnly: true },
  // "<O> access", the ceiling of every workspace of the organization (or another of its
  // policies, picked in the page): its features, core services and modules.
  // The policies first: Features, Core Services and Modules edit one of them.
  { slug: 'policies', icon: KeyRound, needs: 'policies', group: 'Access' },
  { slug: 'features', icon: SlidersHorizontal, adminOnly: true, group: 'Access' },
  { slug: 'core-services', icon: ServerCog, adminOnly: true, group: 'Access' },
  { slug: 'modules', icon: Package, adminOnly: true, group: 'Access' },
  // The hosts the agents' sandboxes may reach (the floor of every workspace): shown when the
  // organization offers agent sessions (`useOrgFeatureOffered`).
  { slug: 'sandbox-policy', icon: ShieldCheck, adminOnly: true, group: 'Access', feature: 'agent_session' },
  // "<O> access"'s detail, as a workspace's Features group (#1912): read and edited by its owners
  // and admins (and by the platform's, from Platform settings). A to Z, as a workspace's (#1913: Files,
  // Models, Ontologies, Search; #1982: Agents, Apps, Orchestrations, Access › Modules on their
  // kinds), with its icons. Folded under Access › Features in the column.
  { slug: 'agents', icon: Bot, adminOnly: true, group: 'Features' },
  { slug: 'apps', icon: LayoutGrid, adminOnly: true, group: 'Features' },
  { slug: 'datasets', icon: Database, adminOnly: true, group: 'Features' },
  { slug: 'files', icon: Files, adminOnly: true, group: 'Features' },
  { slug: 'models', icon: Cpu, adminOnly: true, group: 'Features' },
  { slug: 'ontologies', icon: BrainCircuit, adminOnly: true, group: 'Features' },
  { slug: 'orchestrations', icon: Network, adminOnly: true, group: 'Features' },
  { slug: 'search', icon: Search, adminOnly: true, group: 'Features' },
  { slug: 'vectors', icon: VectorsIcon, adminOnly: true, group: 'Features' },
  { slug: 'domains', icon: Globe, adminOnly: true, hidden: true },
  { slug: 'servers', icon: Server, adminOnly: true, hidden: true },
  { slug: 'services', icon: Boxes, adminOnly: true, hidden: true },
  { slug: 'billing', icon: CreditCard, adminOnly: true, hidden: true },
];

export function isOrgAdminRole(role: string | null | undefined): boolean {
  return role === 'owner' || role === 'admin';
}

/**
 * Whether Organization settings opens for the caller here, as the Settings tabs decide
 * it (`hooks/use-organization-settings-access.ts`, `opensOrganization`): `admin` for its
 * owners and admins (every section), `iam` for someone else IAM shows a page of Access (those
 * pages alone, and a member's page from them), `none` for anyone else (no section: the pages
 * say so), `unknown` until the role (and, for a non-admin, the access) is read.
 */
export type OrgSettingsAccess = 'admin' | 'iam' | 'none' | 'unknown';

export function orgSettingsAccess({
  role,
  roleKnown,
  holdsIam,
  accessSettled,
}: {
  role: string | null | undefined;
  roleKnown: boolean;
  holdsIam: boolean;
  accessSettled: boolean;
}): OrgSettingsAccess {
  if (isOrgAdminRole(role)) return 'admin';
  if (!roleKnown || !accessSettled) return 'unknown';
  return holdsIam ? 'iam' : 'none';
}

type OrgSettingsNavOptions = {
  access?: AccessView | null;
  readsAnalytics?: boolean;
  /** False while `GET /access` has not answered: an owner or admin keeps Access listed. */
  accessKnown?: boolean;
  /** False while the analytics read has not answered: an owner or admin keeps Analytics listed. */
  analyticsKnown?: boolean;
  /** The features the organization is known to offer: an entry of a feature shows only then. */
  offered?: Partial<Record<string, boolean>>;
};

/** The sections the caller sees, from their role there and IAM's access at its container:
 *  the Access pages for whoever IAM lets open each, the rest for its owners and admins. */
export function orgSettingsSectionsForRole(
  role: string | null | undefined,
  {
    access = null,
    readsAnalytics = false,
    accessKnown = true,
    analyticsKnown = true,
    offered,
  }: OrgSettingsNavOptions = {}
): OrgSettingsSection[] {
  const admin = isOrgAdminRole(role);
  return orgSettingsNav.filter((item) => {
    if (item.hidden) return false;
    if (item.feature && offered?.[item.feature] !== true) return false;
    // An owner or admin sees the entry at once. A read that then says no takes it off.
    if (item.needs === 'analytics') return (admin && readsAnalytics) || (admin && !analyticsKnown);
    if (item.needs) return opensSection(access, item.needs) || (admin && !accessKnown);
    return admin;
  });
}

/** The sections the caller sees (`orgSettingsSectionsForRole`), named by `label` in the page's language. */
export function orgSettingsNavForRole(
  role: string | null | undefined,
  { label, ...options }: OrgSettingsNavOptions & { label: OrgSettingsNavLabel }
): OrgSettingsNavItem[] {
  return orgSettingsSectionsForRole(role, options).map((item) => ({ ...item, label: label(item.slug) }));
}

/**
 * Where a section someone may not open sends them, or null to stay: an organization's
 * owners and admins stay anywhere; someone who holds only `iam:` rights there goes to the
 * first page of Access they hold, with a role below admin or with none (a platform admin who
 * is no member), and stays on those pages and on a member's page (``memberPage``, which shows
 * them what that person holds); anyone else stays, and the layout shows that they have no
 * access. Nothing is decided before the role is known (``roleKnown``: read, or refused, which
 * is no role) and, for a non-admin, before the access was read (``accessSettled``): a member
 * who holds `iam:` rights through a group is not bounced off Access while that read is in flight.
 */
export function orgSectionRedirect({
  section,
  memberPage = false,
  role,
  roleKnown,
  access,
  accessSettled,
}: {
  section: string | null;
  memberPage?: boolean;
  role: string | null;
  roleKnown: boolean;
  access: AccessView | null;
  accessSettled: boolean;
}): string | null {
  if (!section || !roleKnown || isOrgAdminRole(role) || !accessSettled) return null;
  const held: string[] = orgSettingsSectionsForRole(role, { access }).map((item) => item.slug);
  if (held.length === 0 || held.includes(section) || (section === 'users' && memberPage)) return null;
  return held[0];
}

export function orgSettingsIndexPath(orgId: string): string {
  return `/organizations/${orgId}/settings`;
}

export function orgSettingsSectionPath(orgId: string, slug: string): string {
  return `/organizations/${orgId}/settings/${slug}`;
}

/** The features with a page in the organization's Features group, by key (`chat`'s is Models,
 *  `ontology`'s Ontologies, as a workspace's `FEATURE_PAGES`). */
const ORG_FEATURE_PAGES: Readonly<Record<string, string>> = {
  agents: 'agents',
  apps: 'apps',
  datasets: 'datasets',
  files: 'files',
  chat: 'models',
  ontology: 'ontologies',
  orchestrations: 'orchestrations',
  search: 'search',
  vectors: 'vectors',
};

/** The page a row of the organization's Access › Features links to; null for a feature with none. */
export function orgFeaturePage(orgId: string, key: string): string | null {
  const slug = Object.hasOwn(ORG_FEATURE_PAGES, key) ? ORG_FEATURE_PAGES[key] : null;
  return slug ? orgSettingsSectionPath(encodeURIComponent(orgId), slug) : null;
}
