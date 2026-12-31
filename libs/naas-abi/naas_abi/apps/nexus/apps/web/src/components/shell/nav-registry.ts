import {
  Boxes, Bot, BrainCircuit, Code, Database, Files, FileText, GraphStar, Home, LayoutGrid, Map as MapIcon,
  MessageSquare, Network, Presentation, Search, Settings, SquareKanban, Store, Table2,
  type LucideIcon,
} from 'lucide-react';
import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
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

/**
 * Its name and the dock's tooltip are in the catalog, by id (`shell.nav.items.<id>.label` and
 * `.description`): read them with `useNavText()`, or `navLabelKey(id)` where a key is wanted.
 */
export interface NavFeature {
  id: NavFeatureId;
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
  { id: 'chat', icon: MessageSquare, href: '/chat', feature: 'chat', dock: 'nav', mobile: 'full', phone: 'tab' },
  { id: 'apps', icon: LayoutGrid, href: '/apps', dock: 'nav', mobile: 'read', phone: 'tab', phoneFlag: 'apps' },
  { id: 'files', icon: Files, href: '/files', feature: 'files', dock: 'nav', mobile: 'full', phone: 'tab' },
  { id: 'home', icon: Home, href: '/home', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'search', icon: Search, href: '/search', feature: 'search', dock: 'nav', mobile: 'full', phone: 'more' },
  { id: 'documents', icon: FileText, href: '/documents', feature: 'documents', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'slides', icon: Presentation, href: '/slides', feature: 'slides', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'sheets', icon: Table2, href: '/sheets', feature: 'sheets', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'maps', icon: MapIcon, href: '/maps', feature: 'maps', dock: 'nav', mobile: 'read', phone: 'more' },
  // Not in D1 (the work platform was not audited): read, like the other boards.
  { id: 'work', icon: SquareKanban, href: '/work', feature: 'work', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'agent-sessions', icon: Bot, href: '/agent-sessions', feature: 'agent_session', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'orchestrations', icon: Network, href: '/orchestrations', feature: 'orchestrations', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'marketplace', icon: Store, href: '/marketplace', feature: 'marketplace', dock: 'nav', mobile: 'read', phone: 'more' },
  { id: 'ontology', icon: BrainCircuit, href: '/ontology', feature: 'ontology', dock: 'nav', mobile: 'desktop-only' },
  { id: 'graph', icon: GraphStar, href: '/graph', home: '/graph/explorer', feature: 'graph', dock: 'nav', mobile: 'desktop-only' },
  { id: 'datasets', icon: Database, href: '/datasets', feature: 'datasets', dock: 'nav', mobile: 'desktop-only' },
  { id: 'vectors', icon: VectorsIcon, href: '/vectors', feature: 'vectors', dock: 'nav', mobile: 'desktop-only' },
  { id: 'code', icon: Code, href: '/code', feature: 'code', dock: 'nav', mobile: 'read', phone: 'more' },
  // The last Settings page visited, at every level. On a phone, Account only (D3): the
  // workspace, organization and platform levels are desktop-only.
  { id: 'settings', icon: Settings, href: '/settings', dock: 'bottom', mobile: 'full', phone: 'more' },
];

/** What the navigation names: its features, and the desktop-only pages that are not one (Verticals). */
export type NavLabelId = NavFeatureId | 'verticals';

/** The catalog key of a navigation name, for code that translates it elsewhere (quick open, a `Message`). */
export function navLabelKey<Id extends NavLabelId>(id: Id) {
  return `shell.nav.items.${id}.label` as const;
}

/** The catalog key of a feature's description (the dock's tooltip). */
export function navDescriptionKey<Id extends NavFeatureId>(id: Id) {
  return `shell.nav.items.${id}.description` as const;
}

/**
 * In a component: the navigation's names and descriptions in the page's language. `section`
 * names any column of the dock, the Workspaces directory included (the top bar's title, a drawer).
 */
export function useNavText() {
  const t = useTranslations('shell.nav.items');
  const tc = useTranslations('common');
  return useMemo(
    () => ({
      label: (id: NavLabelId) => t(`${id}.label`),
      description: (id: NavFeatureId) => t(`${id}.description`),
      section: (id: SidebarSection) => (id === 'workspaces' ? tc('workspaces') : t(`${id}.label`)),
    }),
    [t, tc],
  );
}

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

/** What the desktop-only gate names: the feature (its name is `shell.nav.items.<id>.label`), and its icon. */
export type DesktopOnlyFeature = { id: NavLabelId; icon: LucideIcon };

/**
 * What a phone gates: the registry's desktop-only features, then the pages that are not a
 * feature of the dock (D1: Verticals; IDE and Lab redirect to Code).
 */
const DESKTOP_ONLY_PAGES: readonly (DesktopOnlyFeature & Pick<NavFeature, 'href'>)[] = [
  ...NAV_FEATURES.filter((entry) => entry.mobile === 'desktop-only'),
  { id: 'verticals', icon: Boxes, href: '/verticals' },
  // The coding workspaces open an editor in the browser; the rest of Code opens on a phone.
  { id: 'code', icon: Code, href: '/code/workspaces' },
];

/**
 * The desktop-only feature ``pathname`` belongs to in the workspace ``workspaceId``: a phone
 * shows the gate there. Null for a page a phone opens. The settings levels are their layouts'
 * to gate, under the settings header.
 */
export function desktopOnlyFeatureAt(pathname: string, workspaceId: string | null): DesktopOnlyFeature | null {
  return DESKTOP_ONLY_PAGES.find((page) => isNavFeaturePath(page, pathname, workspaceId)) ?? null;
}
