import { isTransientPanelSection, type SidebarSection } from '@/stores/workspace';
import { SECTION_LABELS } from './sidebar/section-labels';

/** True on a workspace's Home desk (`/workspace/<id>/home`). */
export function isWorkspaceHome(pathname: string | null | undefined, workspaceId: string | null): boolean {
  if (!pathname || !workspaceId) return false;
  const home = `/workspace/${workspaceId}/home`;
  return pathname === home || pathname.startsWith(`${home}/`);
}

/**
 * The section column a page shows. Home is a desk, not a column: whatever
 * section the store still holds (a reload, the top bar toggle, a section
 * opened before navigating), Home shows none. Only the Workspaces panel the
 * workspace mark opens may sit over it.
 */
export function panelSectionOnPage(
  section: SidebarSection | null,
  pathname: string | null | undefined,
  workspaceId: string | null,
): SidebarSection | null {
  if (section !== 'workspaces' && isWorkspaceHome(pathname, workspaceId)) return null;
  return section;
}

/** Sections with no column of their own: Home is a desk, Settings a full-screen shell. */
const NO_COLUMN_SECTIONS = new Set<SidebarSection>(['home', 'workspaces', 'settings']);

/** The section whose column belongs to the page (`/workspace/<id>/apps…` → `apps`), if any. */
export function pageSection(
  pathname: string | null | undefined,
  workspaceId: string | null,
): SidebarSection | null {
  if (!pathname || !workspaceId) return null;
  const prefix = `/workspace/${workspaceId}/`;
  if (!pathname.startsWith(prefix)) return null;
  const segment = pathname.slice(prefix.length).split(/[/?#]/)[0];
  const section = (Object.keys(SECTION_LABELS) as SidebarSection[]).find((s) => s === segment);
  return section && !NO_COLUMN_SECTIONS.has(section) ? section : null;
}

/**
 * The column the top bar's « Open panel » opens (#1665): the page's own, so an app
 * opened from a link shows Apps; elsewhere the last one used, else Chat.
 */
export function panelSectionToOpen(
  pathname: string | null | undefined,
  workspaceId: string | null,
  lastActive: SidebarSection | null,
): SidebarSection {
  const onPage = pageSection(pathname, workspaceId);
  if (onPage) return onPage;
  return lastActive && !isTransientPanelSection(lastActive) && !NO_COLUMN_SECTIONS.has(lastActive)
    ? lastActive
    : 'chat';
}

/**
 * What the dock should do with the feature column when the path changes.
 * `'keep'` leaves the stored column: a refresh must not reopen one the user
 * closed. An open one follows the page, on a refresh as on later navigations.
 *
 * A stored column of `null` is closed only once a column was ever open
 * (`lastPanel`, the last one, kept across reloads). With neither, no column was
 * chosen yet: a first load opens the page's own (`/code/new` straight from a
 * link gets the repository column and title, #2115).
 */
export type PanelFromPathChange = 'keep' | SidebarSection | null;

export function panelFromPathChange(input: {
  previousPath: string | null;
  pathname: string;
  urlSection: SidebarSection | null;
  keepPanelClosed: boolean;
  currentPanel: SidebarSection | null;
  /** The last column that was open (`lastActivePanelSection`); null when none ever was. */
  lastPanel: SidebarSection | null;
}): PanelFromPathChange {
  const { previousPath, pathname, urlSection, keepPanelClosed, currentPanel, lastPanel } = input;
  if (previousPath === pathname) return 'keep';
  if (keepPanelClosed) return null;
  if (urlSection === null) {
    if (pathname.includes('/admin/')) return null;
    return 'keep';
  }
  if (urlSection === 'home') {
    return currentPanel === 'workspaces' ? 'keep' : null;
  }
  const closed = currentPanel === null && lastPanel !== null;
  if (previousPath === null && closed) return 'keep';
  return urlSection;
}
