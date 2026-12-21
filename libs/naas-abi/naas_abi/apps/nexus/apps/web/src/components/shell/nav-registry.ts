import {
  Boxes, Bot, BrainCircuit, Code, Database, Files, FileText, GraphStar, Home, LayoutGrid, Map as MapIcon,
  MessageSquare, Network, Presentation, Search, Settings, SquareKanban, Store, Table2,
  type LucideIcon,
} from 'lucide-react';
import type { FeatureKey } from '@/lib/feature-access';
import type { SidebarSection } from '@/stores/workspace';
import { VectorsIcon } from '@/components/vectors/vectors-icon';
import { getWorkspacePath } from './sidebar/utils';

/**
 * How a feature works on a phone (decision D1 of #2094): `full` is designed for touch,
 * `read` is readable with light actions, `desktop-only` says "open on a larger screen".
 */
export type MobileLevel = 'full' | 'read' | 'desktop-only';

/** Where a phone offers a feature: a tab of the bottom bar, or the More sheet. */
export type PhonePlace = 'tab' | 'more';

export type NavFeatureId = Exclude<SidebarSection, 'workspaces'>;

export interface NavFeature {
  id: NavFeatureId;
  label: string;
  /** The dock's tooltip. */
  description: string;
  icon: LucideIcon;
  /** The feature's pages, under the workspace: a page under it is the feature's. */
  href: string;
  /** Its top page, when it is not ``href``. */
  home?: string;
  /** The feature flag that turns it on; none: always on. */
  feature?: FeatureKey;
  /** The dock's reorderable list, or pinned under it. */
  dock: 'nav' | 'bottom';
  mobile: MobileLevel;
  /** Where a phone offers it; none for a desktop-only feature. */
  phone?: PhonePlace;
  /**
   * A workspace flag that takes it off the phone when the workspace turns it off, whatever
   * the role holds (Apps: a member opens the apps the API lets them, #2115). The dock keeps it.
   */
  phoneFlag?: FeatureKey;
}

/**
 * Every feature of the workspace's navigation, once: the desktop dock, the phone's
 * bottom bar and its More sheet are built from it. The order is the phone's (the bar's
 * tabs, then the sheet); the dock orders its list by `DEFAULT_NAV_ORDER` and the
 * person's own order.
 */
export const NAV_FEATURES: readonly NavFeature[] = [
  { id: 'chat', label: 'Chat', description: 'Conversations with Abi and your team', icon: MessageSquare, href: '/chat', feature: 'chat', dock: 'nav', mobile: 'full', phone: 'tab' },
  { id: 'apps', label: 'Apps', description: 'Installed and available apps', icon: LayoutGrid, href: '/apps', dock: 'nav', mobile: 'read', phone: 'tab', phoneFlag: 'apps' },
  { id: 'files', label: 'Files', description: 'Browse and manage workspace files', icon: Files, href: '/files', feature: 'files', dock: 'nav', mobile: 'full', phone: 'tab' },
  { id: 'home', label: 'Home', description: 'Workspace overview and shortcuts', icon: Home, href: '/home', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'search', label: 'Search', description: 'Search people, organizations and more', icon: Search, href: '/search', feature: 'search', dock: 'nav', mobile: 'full', phone: 'more' },
  { id: 'documents', label: 'Documents', description: 'Create and edit rich documents', icon: FileText, href: '/documents', feature: 'documents', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'slides', label: 'Slides', description: 'Create and edit presentation decks', icon: Presentation, href: '/slides', feature: 'slides', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'sheets', label: 'Sheets', description: 'Spreadsheets with HTML source and XLSX export', icon: Table2, href: '/sheets', feature: 'sheets', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'maps', label: 'Maps', description: 'Geographic and network presence maps', icon: MapIcon, href: '/maps', feature: 'maps', dock: 'nav', mobile: 'read', phone: 'more' },
  // Not in D1 (the work platform was not audited): read, like the other boards.
  { id: 'work', label: 'Work', description: 'Tasks that move through a workflow, with agents at each stage', icon: SquareKanban, href: '/work', feature: 'work', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'agent-sessions', label: 'Agent sessions', description: 'Your sessions with agents that work in a sandbox', icon: Bot, href: '/agent-sessions', feature: 'agent_session', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'orchestrations', label: 'Orchestrations', description: 'Jobs and workflows: schedules, runs and failures', icon: Network, href: '/orchestrations', feature: 'orchestrations', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'marketplace', label: 'Marketplace', description: 'Discover and install new apps', icon: Store, href: '/marketplace', feature: 'marketplace', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'ontology', label: 'Ontology', description: 'Explore ontology classes and relations', icon: BrainCircuit, href: '/ontology', feature: 'ontology', dock: 'nav', mobile: 'desktop-only' },
  { id: 'graph', label: 'Knowledge Graph', description: 'Browse the knowledge graph', icon: GraphStar, href: '/graph', home: '/graph/explorer', feature: 'graph', dock: 'nav', mobile: 'desktop-only' },
  { id: 'datasets', label: 'Datasets', description: 'Manage structured datasets', icon: Database, href: '/datasets', feature: 'datasets', dock: 'nav', mobile: 'desktop-only' },
  { id: 'vectors', label: 'Vectors', description: 'Vector collections: inspect and search embeddings', icon: VectorsIcon, href: '/vectors', feature: 'vectors', dock: 'nav', mobile: 'desktop-only' },
  { id: 'code', label: 'Code', description: 'Code editor and repositories', icon: Code, href: '/code', feature: 'code', dock: 'nav', mobile: 'desktop-only' },
  // The last Settings page visited, at every level. On a phone, Account only (D3): the
  // workspace, organization and platform levels are desktop-only.
  { id: 'settings', label: 'Settings', description: 'Account, workspace, organization and platform settings', icon: Settings, href: '/settings', dock: 'bottom', mobile: 'full', phone: 'more' },
];

const BY_ID = new Map<NavFeatureId, NavFeature>(NAV_FEATURES.map((entry) => [entry.id, entry]));

/** The registry entry of ``id``, if it is a feature of the navigation. */
export function navFeature(id: SidebarSection | null | undefined): NavFeature | undefined {
  return id && id !== 'workspaces' ? BY_ID.get(id) : undefined;
}

/** How ``id`` works on a phone (the desktop-only gate reads `desktopOnlyFeatureAt`). */
export function mobileLevelOf(id: NavFeatureId): MobileLevel {
  return BY_ID.get(id)!.mobile;
}

/** ``entry``'s top page in the workspace ``workspaceId``. */
export function navHomePath(entry: NavFeature, workspaceId: string | null): string {
  return getWorkspacePath(workspaceId, entry.home ?? entry.href);
}

/** Whether the workspace turned ``entry`` on (`mergeFeatureFlags` of the role and the flags). */
export function isNavFeatureOn(entry: NavFeature, features: Partial<Record<FeatureKey, boolean>>): boolean {
  return !entry.feature || features[entry.feature] === true;
}

/**
 * The entries one navigation surface shows, among those the workspace turned on.
 * ``workspaceFlags``: the workspace's own flags, which take a `phoneFlag` entry off a phone.
 */
export function navEntries(
  surface: 'dock' | 'dock-bottom' | 'phone-tabs' | 'phone-more',
  features: Partial<Record<FeatureKey, boolean>>,
  workspaceFlags: Partial<Record<FeatureKey, boolean>> = {},
): NavFeature[] {
  const shown = (entry: NavFeature) => {
    if (surface === 'dock') return entry.dock === 'nav';
    if (surface === 'dock-bottom') return entry.dock === 'bottom';
    if (entry.phoneFlag && workspaceFlags[entry.phoneFlag] === false) return false;
    return entry.mobile !== 'desktop-only' && entry.phone === (surface === 'phone-tabs' ? 'tab' : 'more');
  };
  return NAV_FEATURES.filter((entry) => shown(entry) && isNavFeatureOn(entry, features));
}

/** Whether ``pathname`` is one of ``entry``'s pages in the workspace ``workspaceId``. */
export function isNavFeaturePath(entry: Pick<NavFeature, 'href'>, pathname: string, workspaceId: string | null): boolean {
  const base = getWorkspacePath(workspaceId, entry.href);
  return pathname === base || pathname.startsWith(`${base}/`);
}

/** What the desktop-only gate names: the feature, and its icon. */
export type DesktopOnlyFeature = { label: string; icon: LucideIcon };

/**
 * What a phone gates: the registry's desktop-only features, then the pages that are not a
 * feature of the dock (D1: Verticals; IDE and Lab redirect to Code).
 */
const DESKTOP_ONLY_PAGES: readonly (DesktopOnlyFeature & Pick<NavFeature, 'href'>)[] = [
  ...NAV_FEATURES.filter((entry) => entry.mobile === 'desktop-only'),
  { label: 'Verticals', icon: Boxes, href: '/verticals' },
];

/**
 * The desktop-only feature ``pathname`` belongs to in the workspace ``workspaceId``: a phone
 * shows the gate there. Null for a page a phone opens. The settings levels are their layouts'
 * to gate, under the settings header.
 */
export function desktopOnlyFeatureAt(pathname: string, workspaceId: string | null): DesktopOnlyFeature | null {
  return DESKTOP_ONLY_PAGES.find((page) => isNavFeaturePath(page, pathname, workspaceId)) ?? null;
}
