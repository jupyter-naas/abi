'use client';

import { useEffect, useRef, useState } from 'react';
import { usePathname } from 'next/navigation';
import { useIsMobile, isMobileViewport } from '@/hooks/use-is-mobile';
import { MEDIA } from '@/lib/breakpoints';
import { ACTIVITY_PANE_WIDTH, CONTENT_MIN_WIDTH, DOCK_WIDTH_MIN } from '@/lib/shell-columns';
import { useViewport } from '@/lib/use-viewport';
import { useWorkspaceStore, type SidebarSection } from '@/stores/workspace';
import { panelSectionOnPage } from './home-route';

/** The side panes around the content: the feature column (or Workspaces), Activity, the Abi pane. */
export type ShellPane = 'column' | 'activity' | 'ai';

/**
 * The tablet shell (768-1023 px, #2101): a compact dock, and the panes as drawers over the
 * content. A phone held sideways is that wide too, but it gets the mobile shell.
 */
export function useIsTabletShell(): boolean {
  const { size } = useViewport();
  const isMobile = useIsMobile();
  return size === 'tablet' && !isMobile;
}

/** The same, read now (client only): for an effect that must not act on the hook's first, desktop, value. */
export function isTabletShellViewport(): boolean {
  return window.matchMedia(MEDIA.tablet).matches && !isMobileViewport();
}

/** Which of several panes opened at once counts as the newest. */
const OPEN_ORDER: readonly ShellPane[] = ['ai', 'activity', 'column'];

/** The open panes, newest first: the ones that just opened lead, the others keep their place. */
export function nextPaneOrder(previous: readonly ShellPane[], open: Record<ShellPane, boolean>): ShellPane[] {
  const opened = OPEN_ORDER.filter((pane) => open[pane] && !previous.includes(pane));
  return [...opened, ...previous.filter((pane) => open[pane])];
}

/**
 * The open panes to close so the content keeps its room. On a tablet the panes are drawers
 * over the content, one at a time: the newest stays. Wider, they sit beside the content: newest
 * first, a pane stays while it fits beside the newer ones and `CONTENT_MIN_WIDTH` of content
 * (`room` is the width right of the dock). The newest always stays: its width gives way instead.
 */
export function panesToClose(
  newestFirst: readonly ShellPane[],
  widths: Record<ShellPane, number>,
  room: number,
  tablet: boolean,
): ShellPane[] {
  if (tablet) return newestFirst.slice(1);
  let left = room - CONTENT_MIN_WIDTH;
  return newestFirst.filter((pane, index) => {
    const fits = index === 0 || widths[pane] <= left;
    if (fits) left -= widths[pane];
    return !fits;
  });
}

/**
 * Close a pane for the shell, for good: the Abi pane does not give back the column it closed
 * when it opened (the store's rule when the person closes it), since that column would then
 * push out, or cover, what is open now.
 */
export function closeShellPane(pane: ShellPane): void {
  const ws = useWorkspaceStore.getState();
  if (pane === 'column') {
    ws.setActivePanelSection(null);
  } else if (pane === 'activity') {
    ws.setActivityPanelOpen(false);
  } else {
    // No column open: setting none again drops the one the pane holds.
    if (ws.activePanelSection === null) ws.setActivePanelSection(null);
    ws.setContextPanelOpen(false);
  }
}

/** The window's width, kept up to date (0 until mounted). */
function useWindowWidth(): number {
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const read = () => setWidth(window.innerWidth);
    read();
    window.addEventListener('resize', read);
    return () => window.removeEventListener('resize', read);
  }, []);
  return width;
}

/**
 * The desktop and tablet shell's rules for its side panes (#2101). On a tablet they are
 * drawers, one at a time, and a navigation closes the Abi and Activity drawers (the dock closes
 * the column's: it knows which navigations it started). Wider, they sit beside the content, and
 * the older ones close when the content would be left narrower than `CONTENT_MIN_WIDTH`.
 * Returns whether the shell is the tablet's, and the column the page shows.
 */
export function useShellPanes(): { tablet: boolean; column: SidebarSection | null } {
  const tablet = useIsTabletShell();
  const isMobile = useIsMobile();
  const pathname = usePathname();
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const storedColumn = useWorkspaceStore((s) => s.activePanelSection);
  const column = panelSectionOnPage(storedColumn, pathname, workspaceId);
  const activity = useWorkspaceStore((s) => s.activityPanelOpen);
  const ai = useWorkspaceStore((s) => s.contextPanelOpen);
  const columnWidth = useWorkspaceStore((s) => s.sectionPanelWidth);
  const aiWidth = useWorkspaceStore((s) => s.aiPaneWidth);
  const dockWidth = useWorkspaceStore((s) => s.dockWidth);
  const windowWidth = useWindowWidth();

  const order = useRef<ShellPane[]>([]);
  useEffect(() => {
    order.current = nextPaneOrder(order.current, { column: column !== null, activity, ai });
    if (isMobile || !windowWidth) return;
    const room = windowWidth - (tablet ? DOCK_WIDTH_MIN : dockWidth);
    const widths = { column: columnWidth, activity: ACTIVITY_PANE_WIDTH, ai: aiWidth };
    panesToClose(order.current, widths, room, tablet).forEach(closeShellPane);
    // A tablet has room for one drawer: the column the Abi pane closed does not come back
    // when the pane closes, whichever control closes it.
    const ws = useWorkspaceStore.getState();
    if (tablet && ai && ws.activePanelSection === null && ws.panelSectionBeforePane !== null) {
      ws.setActivePanelSection(null);
    }
  }, [column, activity, ai, tablet, isMobile, windowWidth, dockWidth, columnWidth, aiWidth]);

  // Read now, not from the hook: on the first load the hook still says desktop. This runs
  // after the page's own effects, so a pane a page opens on arrival stays closed on a tablet.
  useEffect(() => {
    if (!isTabletShellViewport()) return;
    const ws = useWorkspaceStore.getState();
    if (ws.contextPanelOpen) closeShellPane('ai');
    if (ws.activityPanelOpen) closeShellPane('activity');
  }, [pathname]);

  return { tablet, column };
}
