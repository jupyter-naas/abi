import type { LucideIcon } from 'lucide-react';
import {
  ServerCog,
  Activity,
  Archive,
  BarChart3,
  Blocks,
  Bot,
  BrainCircuit,
  Braces,
  Building2,
  Cable,
  Cpu,
  FlaskConical,
  Gauge,
  GitBranch,
  Globe,
  HardDrive,
  Hash,
  IdCardLanyard,
  KeyRound,
  Languages,
  Layers,
  LayoutGrid,
  LockKeyhole,
  Mail,
  Megaphone,
  MessagesSquare,
  Network,
  Workflow,
  Package,
  PackageCheck,
  Palette,
  Radar,
  ArrowLeftRight,
  Server,
  Database,
  Files,
  Search,
  SlidersHorizontal,
  Spline,
  Table2,
  TerminalSquare,
  Users,
  Group,
  Waypoints,
  Zap,
  GraphStar,
} from 'lucide-react';
import { PLATFORM_ACCESS_PATH, platformAccessPath } from '@/components/access/access-paths';
import { ACCESS_SECTIONS, type AccessSection } from '@/components/access/access-sections';
import {
  INFRASTRUCTURE_DIAGRAMS_PATH,
  INFRASTRUCTURE_LAYERS_PATH,
  OBSERVABILITY_VIEWS,
  SYSTEM_VIEWS,
  systemViewPath,
  type SystemView,
} from '../system/system-tabs';
import { MANAGE_PLATFORM_ANNOUNCEMENTS, PLATFORM_ANNOUNCEMENTS_PATH } from '../announcements/announcements-path';
import { PLATFORM_ANALYTICS_PATH } from '../analytics/analytics-path';
import { PLATFORM_WORKFLOWS_PATH } from '../resources/workflows/workflows-path';
import { PLATFORM_DRIVES_PATH } from '../drives/drives-model';
import { PLATFORM_GENERAL_PATH } from '../general/general-model';
import { PLATFORM_LANGUAGE_PATH, UPDATE_PLATFORM_LANGUAGES } from '../language/language-path';
import { PLATFORM_ORGANIZATIONS_PATH } from '../organizations/organizations-model';
import { PLATFORM_THEME_PATH } from '../theme/theme-model';
import { PLATFORM_USERS_PATH } from '../users/users-model';
import { PLATFORM_TABLES_PATH } from './tables';
import { PLATFORM_FEATURE_PAGES } from '../features/features-paths';

export { platformFeaturePage } from '../features/features-paths';
import { safeDecode } from './page-helpers';
import type { CatalogMessages } from '@/i18n/messages';
import { SERVICE_PAGES, servicePagePath, servicePagesIn } from './service-pages';
import { VectorsIcon } from '@/components/vectors/vectors-icon';

/**
 * The platform's pages, outside any organization or workspace: the Platform tab of
 * Settings. Each item names what opening it takes; the shell shows the items the caller
 * holds (asked of IAM with `GET /api/iam/admin/access`) and a 403 page when there are
 * none. The API checks every call itself: this only decides what is shown.
 *
 * The groups answer one question each, in the order an administrator asks them: what the
 * platform is and who is on it (Administration), who may do what (Access: the policies,
 * where rights come from, then the groups and accounts that hold them), is it running
 * (System, with the map of the code), what happened (Activity), what is connected
 * (Resources), what is stored (Data). Each page has one home.
 */

/** What an item needs: one action, or any of several. */
export type PlatformSettingsNeed = { action: string } | { anyOf: readonly string[] };

export const READ_SYSTEM: PlatformSettingsNeed = { action: 'nexus:ReadSystem' };

/** An item's name: a key of `settings.platform.nav.items` (the catalog), several items may share one. */
export type PlatformNavItemKey = keyof CatalogMessages['settings']['platform']['nav']['items'];

/** A group's heading: a key of `settings.platform.nav.groups`. */
export type PlatformNavGroupKey = keyof CatalogMessages['settings']['platform']['nav']['groups'];

export type PlatformSettingsNavItem = {
  id: string;
  /** Its name, translated where the column shows it (`usePlatformSettingsNavText`). */
  labelKey: PlatformNavItemKey;
  href: string;
  icon: LucideIcon;
  needs: PlatformSettingsNeed;
};

export type PlatformSettingsNavGroupDef = {
  /** Shown above the items; null: no heading (the first group, named by the Platform tab). */
  labelKey: PlatformNavGroupKey | null;
  items: PlatformSettingsNavItem[];
};

/** A group with its heading and its items' names in the page's language: what the column shows. */
export type PlatformSettingsNavGroup = {
  label: string | null;
  items: (PlatformSettingsNavItem & { label: string })[];
};

/** The names of the column's groups and items, in the page's language (`usePlatformSettingsNavText`). */
export type PlatformNavText = {
  group: (key: PlatformNavGroupKey) => string;
  item: (key: PlatformNavItemKey) => string;
};

/** The caller's actions, as `GET /api/iam/admin/access` answers them. */
export type PlatformActions = Record<string, boolean>;

export const PLATFORM_SETTINGS_INDEX = '/settings';

const SYSTEM_LABELS: Record<SystemView, PlatformNavItemKey> = {
  overview: 'overview',
  services: 'services',
  orchestrations: 'orchestrations',
  agents: 'agents',
  modules: 'modules',
  nats: 'nats',
  traces: 'traces',
  events: 'activity',
  requests: 'requests',
};

const SYSTEM_ICONS: Record<SystemView, LucideIcon> = {
  overview: Gauge,
  services: Server,
  orchestrations: Network,
  agents: Bot,
  modules: Blocks,
  nats: Cable,
  traces: Waypoints,
  events: Activity,
  requests: ArrowLeftRight,
};

/** The icon of each service's page: its view's icon (services/), one per page of the sidebar. */
export const SERVICE_ICONS: Record<string, LucideIcon> = {
  discovery: Radar,
  bus: MessagesSquare,
  model_registry: Cpu,
  secret: LockKeyhole,
  email: Mail,
  source_control: GitBranch,
  coding_environment: TerminalSquare,
  triple_store: GraphStar,
  vector_store: VectorsIcon,
  document: Braces,
  dataset: Database,
  object_storage: HardDrive,
  keyvalue: Hash,
  cache: Zap,
};

function systemItem(id: SystemView): PlatformSettingsNavItem {
  const view = SYSTEM_VIEWS.find((v) => v.id === id) ?? SYSTEM_VIEWS[0];
  return {
    id: `system-${view.id}`,
    labelKey: SYSTEM_LABELS[view.id],
    href: systemViewPath(view.id),
    icon: SYSTEM_ICONS[view.id],
    needs: READ_SYSTEM,
  };
}

function serviceItem(service: string): PlatformSettingsNavItem {
  const page = SERVICE_PAGES.find((p) => p.service === service);
  return {
    id: `service-${service}`,
    labelKey: page?.labelKey ?? 'unknownService',
    href: servicePagePath(service),
    icon: SERVICE_ICONS[service],
    needs: READ_SYSTEM,
  };
}

export const NEXUS_TABLES_ITEM: PlatformSettingsNavItem = {
  id: 'tables',
  labelKey: 'tables',
  href: PLATFORM_TABLES_PATH,
  icon: Table2,
  needs: READ_SYSTEM,
};

/** The site's identity, which every organization on the platform shares. */
export const GENERAL_ITEM: PlatformSettingsNavItem = {
  id: 'general',
  labelKey: 'general',
  href: PLATFORM_GENERAL_PATH,
  icon: Globe,
  needs: READ_SYSTEM,
};

/** The design kit, every component in its states: the reference a new page is built from. */
export const THEME_ITEM: PlatformSettingsNavItem = {
  id: 'theme',
  labelKey: 'theme',
  href: PLATFORM_THEME_PATH,
  icon: Palette,
  needs: READ_SYSTEM,
};

/** Every text of Nexus, in every language: for whoever may change them. */
export const LANGUAGE_ITEM: PlatformSettingsNavItem = {
  id: 'language',
  labelKey: 'language',
  href: PLATFORM_LANGUAGE_PATH,
  icon: Languages,
  needs: { action: UPDATE_PLATFORM_LANGUAGES },
};

/** The banner everyone signed in sees: for whoever may write it. */
export const ANNOUNCEMENTS_ITEM: PlatformSettingsNavItem = {
  id: 'announcements',
  labelKey: 'announcements',
  href: PLATFORM_ANNOUNCEMENTS_PATH,
  icon: Megaphone,
  needs: { action: MANAGE_PLATFORM_ANNOUNCEMENTS },
};

export const ORGANIZATIONS_ITEM: PlatformSettingsNavItem = {
  id: 'organizations',
  labelKey: 'organizations',
  href: PLATFORM_ORGANIZATIONS_PATH,
  icon: Building2,
  needs: READ_SYSTEM,
};

/** The accounts, and each person's page: what they hold, at every level. Whoever may list
 *  who holds what (`iam:ListAttachments`) opens it too: the people who hold something. */
export const USERS_ITEM: PlatformSettingsNavItem = {
  id: 'users',
  labelKey: 'users',
  href: PLATFORM_USERS_PATH,
  icon: Users,
  needs: { anyOf: ['nexus:ListUsers', 'iam:ListAttachments'] },
};

/** The platform's usage across every organization, as an organization's Analytics shows its own. */
export const ANALYTICS_ITEM: PlatformSettingsNavItem = {
  id: 'analytics',
  labelKey: 'analytics',
  href: PLATFORM_ANALYTICS_PATH,
  icon: BarChart3,
  needs: READ_SYSTEM,
};

/** The storage backends: where the platform stores files (read-only). */
/** Resources › Workflows: every workflow and pipeline of the modules, read only. */
export const WORKFLOWS_ITEM: PlatformSettingsNavItem = {
  id: 'workflows',
  labelKey: 'workflows',
  href: PLATFORM_WORKFLOWS_PATH,
  icon: Workflow,
  needs: READ_SYSTEM,
};

export const DRIVES_ITEM: PlatformSettingsNavItem = {
  id: 'drives',
  labelKey: 'drives',
  href: PLATFORM_DRIVES_PATH,
  icon: Archive,
  needs: { action: 'nexus:ListDrives' },
};

const ACCESS_LABELS: Record<AccessSection, PlatformNavItemKey> = {
  policies: 'policies',
  groups: 'groups',
  'service-accounts': 'serviceAccounts',
  approvals: 'approvals',
  simulator: 'simulator',
};

const ACCESS_ICONS: Record<AccessSection, LucideIcon> = {
  policies: KeyRound,
  groups: Group,
  'service-accounts': IdCardLanyard,
  approvals: PackageCheck,
  simulator: FlaskConical,
};

/** Each page of Access, opened by the action that lists what it shows (`ACCESS_SECTIONS`). */
export const ACCESS_ITEMS: PlatformSettingsNavItem[] = ACCESS_SECTIONS.map((section) => ({
  id: `access-${section.id}`,
  labelKey: ACCESS_LABELS[section.id],
  href: platformAccessPath(section.id),
  icon: ACCESS_ICONS[section.id],
  needs: { anyOf: section.needs },
}));

/** Groups sits with the people, under Users, as in an organization's and a workspace's Settings. */
export const GROUPS_ITEM = ACCESS_ITEMS.find((item) => item.id === 'access-groups') as PlatformSettingsNavItem;
export const POLICIES_ITEM = ACCESS_ITEMS.find((item) => item.id === 'access-policies') as PlatformSettingsNavItem;

/** An organization's Features, Services and Modules (its "<O> access"), picked atop each page
 *  (Features also the platform's; all but Services also New organizations'). For the platform's
 *  admins. */
export const ORGANIZATION_OFFER_ITEMS: PlatformSettingsNavItem[] = [
  { id: 'access-features', labelKey: 'features', href: `${PLATFORM_ACCESS_PATH}/features`, icon: SlidersHorizontal, needs: READ_SYSTEM },
  { id: 'access-core-services', labelKey: 'coreServices', href: `${PLATFORM_ACCESS_PATH}/core-services`, icon: ServerCog, needs: READ_SYSTEM },
  { id: 'access-modules', labelKey: 'modules', href: `${PLATFORM_ACCESS_PATH}/modules`, icon: Package, needs: READ_SYSTEM },
];

/** A feature's detail, A to Z as a workspace's Features group (#1911, #1913), with its icons: the
 *  same feature, the same icon at every level (some are also the stores' or Access › Models'). */
export const FEATURE_DETAIL_ITEMS: PlatformSettingsNavItem[] = [
  // Access › Modules on their kinds (#1982).
  { id: 'features-agents', labelKey: 'agents', href: PLATFORM_FEATURE_PAGES.agents, icon: Bot, needs: READ_SYSTEM },
  { id: 'features-apps', labelKey: 'apps', href: PLATFORM_FEATURE_PAGES.apps, icon: LayoutGrid, needs: READ_SYSTEM },
  { id: 'features-datasets', labelKey: 'datasets', href: PLATFORM_FEATURE_PAGES.datasets, icon: Database, needs: READ_SYSTEM },
  { id: 'features-files', labelKey: 'files', href: PLATFORM_FEATURE_PAGES.files, icon: Files, needs: READ_SYSTEM },
  { id: 'features-models', labelKey: 'models', href: PLATFORM_FEATURE_PAGES.chat, icon: Cpu, needs: READ_SYSTEM },
  { id: 'features-ontologies', labelKey: 'ontologies', href: PLATFORM_FEATURE_PAGES.ontology, icon: BrainCircuit, needs: READ_SYSTEM },
  { id: 'features-orchestrations', labelKey: 'orchestrations', href: PLATFORM_FEATURE_PAGES.orchestrations, icon: Network, needs: READ_SYSTEM },
  { id: 'features-search', labelKey: 'search', href: PLATFORM_FEATURE_PAGES.search, icon: Search, needs: READ_SYSTEM },
  { id: 'features-vectors', labelKey: 'vectors', href: PLATFORM_FEATURE_PAGES.vectors, icon: VectorsIcon, needs: READ_SYSTEM },
];

/** Platform settings › Models: the model sets (who chats with which model directly), read from
 *  their platform policies: for whoever may list the policies. */
export const PLATFORM_MODELS_PATH = '/settings/models';

export const MODELS_ITEM: PlatformSettingsNavItem = {
  id: 'models',
  labelKey: 'models',
  href: PLATFORM_MODELS_PATH,
  icon: BrainCircuit,
  needs: { action: 'iam:ListPolicies' },
};

/** The ABI code as layered planes, then as a diagram: the same snapshot, two views. */
export const LAYERS_ITEM: PlatformSettingsNavItem = {
  id: 'system-layers',
  labelKey: 'layers',
  href: INFRASTRUCTURE_LAYERS_PATH,
  icon: Layers,
  needs: READ_SYSTEM,
};

export const DIAGRAMS_ITEM: PlatformSettingsNavItem = {
  id: 'system-diagrams',
  labelKey: 'diagrams',
  href: INFRASTRUCTURE_DIAGRAMS_PATH,
  icon: Spline,
  needs: READ_SYSTEM,
};

// Discovery sits by Modules and Bus by NATS: each shows the same things as its neighbour,
// until the two pages are one.
/** Pages that keep the shell's padding (Administration: General, Organizations, Users, Analytics;
 * Resources › Drives; and Access). The other pages (System, Activity, Resources, Data)
 * lay out their own panes with their own padding; Nexus tables have their own layout.
 * No page is width-capped anymore: the centered column is retired everywhere. */
const PADDED_ITEM_IDS: ReadonlySet<string> = new Set([
  GENERAL_ITEM.id,
  THEME_ITEM.id,
  LANGUAGE_ITEM.id,
  ANNOUNCEMENTS_ITEM.id,
  ORGANIZATIONS_ITEM.id,
  USERS_ITEM.id,
  ANALYTICS_ITEM.id,
  DRIVES_ITEM.id,
  WORKFLOWS_ITEM.id,
  MODELS_ITEM.id,
  ...ACCESS_ITEMS.map((item) => item.id),
  ...ORGANIZATION_OFFER_ITEMS.map((item) => item.id),
  ...FEATURE_DETAIL_ITEMS.map((item) => item.id),
]);

/** Whether a page lays out its own panes (its own padding, no shell padding). */
export function laysOutOwnPanes(item: Pick<PlatformSettingsNavItem, 'id'>): boolean {
  return item.id !== NEXUS_TABLES_ITEM.id && !PADDED_ITEM_IDS.has(item.id);
}

export const platformSettingsGroups: PlatformSettingsNavGroupDef[] = [
  {
    // No heading: the Platform tab names it, as an organization's first group.
    labelKey: null,
    items: [
      GENERAL_ITEM,
      THEME_ITEM,
      LANGUAGE_ITEM,
      ANNOUNCEMENTS_ITEM,
      ORGANIZATIONS_ITEM,
      USERS_ITEM,
      GROUPS_ITEM,
      ANALYTICS_ITEM,
    ],
  },
  {
    labelKey: 'access',
    items: [
      // Policies first, as in an organization's and a workspace's: the pages below edit one of them.
      POLICIES_ITEM,
      ...ORGANIZATION_OFFER_ITEMS,
      ...ACCESS_ITEMS.filter((item) => item.id !== GROUPS_ITEM.id && item.id !== POLICIES_ITEM.id),
      MODELS_ITEM,
    ],
  },
  {
    labelKey: 'features',
    items: FEATURE_DETAIL_ITEMS,
  },
  {
    labelKey: 'system',
    items: [
      systemItem('overview'),
      systemItem('services'),
      systemItem('modules'),
      serviceItem('discovery'),
      systemItem('agents'),
      systemItem('orchestrations'),
      systemItem('nats'),
      serviceItem('bus'),
      LAYERS_ITEM,
      DIAGRAMS_ITEM,
    ],
  },
  {
    // What happened: the event log, its figures and its types (#1871). Who called the API: the
    // activity log's requests (#1873). How it ran: every call end to end, searched or live
    // (#1872). One group since #1916; their URLs stay where they were.
    labelKey: 'observability',
    items: OBSERVABILITY_VIEWS.map(systemItem),
  },
  {
    labelKey: 'resources',
    // Workflows first: what the modules bring that no feature shows yet.
    items: [WORKFLOWS_ITEM, DRIVES_ITEM, ...servicePagesIn('resources').map((page) => serviceItem(page.service))],
  },
  {
    labelKey: 'data',
    items: [NEXUS_TABLES_ITEM, ...servicePagesIn('data').map((page) => serviceItem(page.service))],
  },
];

export const platformSettingsNav: PlatformSettingsNavItem[] = platformSettingsGroups.flatMap(
  (group) => group.items
);

export function holds(needs: PlatformSettingsNeed, actions: PlatformActions | null): boolean {
  if (!actions) return false;
  if ('action' in needs) return actions[needs.action] === true;
  return needs.anyOf.some((action) => actions[action] === true);
}

/** Groups with their headings and their items' names in the page's language. */
export function labelPlatformSettingsGroups(
  groups: PlatformSettingsNavGroupDef[],
  text: PlatformNavText
): PlatformSettingsNavGroup[] {
  return groups.map((group) => ({
    label: group.labelKey ? text.group(group.labelKey) : null,
    items: group.items.map((item) => ({ ...item, label: text.item(item.labelKey) })),
  }));
}

/** The groups the caller may open, empty groups left out, named in the page's language. */
export function visiblePlatformSettingsGroups(
  actions: PlatformActions | null,
  text: PlatformNavText
): PlatformSettingsNavGroup[] {
  const visible = platformSettingsGroups
    .map((group) => ({ ...group, items: group.items.filter((item) => holds(item.needs, actions)) }))
    .filter((group) => group.items.length > 0);
  return labelPlatformSettingsGroups(visible, text);
}

/** Where `/settings` lands: the first item the caller may open, or null (403). */
export function firstPlatformSettingsPath(actions: PlatformActions | null): string | null {
  return platformSettingsNav.find((item) => holds(item.needs, actions))?.href ?? null;
}

/** The item a path belongs to: the longest href it is, or is under. */
export function platformSettingsItemFor(pathname: string): PlatformSettingsNavItem | null {
  const path = pathname.replace(/[?#].*$/, '').replace(/\/+$/, '') || '/';
  let best: PlatformSettingsNavItem | null = null;
  for (const item of platformSettingsNav) {
    if (path === item.href || path.startsWith(`${item.href}/`)) {
      if (!best || item.href.length > best.href.length) best = item;
    }
  }
  return best;
}

export interface PlatformSettingsRoute {
  isPlatformSettingsRoute: boolean;
  /** An item's page is open, not the index. */
  isDetail: boolean;
  item: PlatformSettingsNavItem | null;
  /** The table on `/settings/tables/<name>[/<row id>]`, decoded. */
  table: string | null;
  /** The row on `/settings/tables/<name>/<row id>`, decoded. */
  rowId: string | null;
}

const PLATFORM_SETTINGS_PATH = /^\/settings(?:\/([^?#]*?))?\/?(?:[?#]|$)/;

export function parsePlatformSettingsRoute(
  pathname: string | null | undefined
): PlatformSettingsRoute {
  const match = pathname ? PLATFORM_SETTINGS_PATH.exec(pathname) : null;
  if (!match) {
    return { isPlatformSettingsRoute: false, isDetail: false, item: null, table: null, rowId: null };
  }
  const segments = (match[1] || '').split('/').filter(Boolean);
  const item = platformSettingsItemFor(`/settings/${segments.join('/')}`);
  const [section, table, ...rest] = segments;
  const isTables = section === 'tables';
  const encodedRowId = isTables ? rest.join('/') : '';
  return {
    isPlatformSettingsRoute: true,
    isDetail: segments.length > 0,
    item,
    table: isTables && table ? safeDecode(table) : null,
    rowId: encodedRowId ? safeDecode(encodedRowId) : null,
  };
}
