'use client';

import { createContext, useContext, useEffect, useRef } from 'react';
import { usePathname } from 'next/navigation';
import { useIsMobile, isMobileViewport } from '@/hooks/use-is-mobile';
import { MEDIA } from '@/lib/breakpoints';
import { ACTIVITY_PANE_WIDTH, CONTENT_MIN_WIDTH } from '@/lib/shell-columns';
import { useViewport } from '@/lib/use-viewport';
import { useWorkspaceStore, type SidebarSection } from '@/stores/workspace';
import { panelSectionOnPage } from './home-route';

/** The side panes around the content: the feature column (or Workspaces), Activity, the Abi pane. */
export type ShellPane = 'column' | 'activity' | 'ai';

/** The tablet shell (#2101): 768-1023 px, but not a phone held sideways (the mobile shell's). */
export function useIsTabletShell(): boolean {
  const { size } = useViewport();
  const isMobile = useIsMobile();
  return size === 'tablet' && !isMobile;
}

/** The same, read now: on a first load the hook still says desktop. */
export function isTabletShellViewport(): boolean {
  return window.matchMedia(MEDIA.tablet).matches && !isMobileViewport();
}

/** True inside a `ShellDrawer`: a pane there has no resize handle and lets the drawer cap it. */
export const InShellDrawer = createContext(false);
export const useInShellDrawer = () => useContext(InShellDrawer);

/** Which of several panes opened at once counts as the newest. */
const OPEN_ORDER: readonly ShellPane[] = ['ai', 'activity', 'column'];

/** The open panes, newest first: the ones that just opened lead, the others keep their place. */
export function nextPaneOrder(previous: readonly ShellPane[], open: Record<ShellPane, boolean>): ShellPane[] {
  const opened = OPEN_ORDER.filter((pane) => open[pane] && !previous.includes(pane));
  return [...opened, ...previous.filter((pane) => open[pane])];
}

/**
 * The panes beside the content that close so it keeps `CONTENT_MIN_WIDTH`: newest first, a pane
 * stays while it fits beside the newer ones (`room`: the width right of the dock). The newest
 * always stays; its width gives way instead.
 */
export function panesToClose(
  newestFirst: readonly ShellPane[],
  widths: Record<ShellPane, number>,
  room: number,
): ShellPane[] {
  let left = room - CONTENT_MIN_WIDTH;
  return newestFirst.filter((pane, index) => {
    const fits = index === 0 || widths[pane] <= left;
    if (fits) left -= widths[pane];
    return !fits;
  });
}

/** Forget the column the Abi pane closed when it opened, so closing the pane does not bring it back. */
function dropHeldColumn(): void {
  const ws = useWorkspaceStore.getState();
  // Setting no column again clears the one the pane holds.
  if (ws.activePanelSection === null && ws.panelSectionBeforePane !== null) ws.setActivePanelSection(null);
}

/** Close a pane for the shell's rules: the Abi pane gives back no column, which would crowd what is open now. */
export function closeShellPane(pane: ShellPane): void {
  const ws = useWorkspaceStore.getState();
  if (pane === 'column') {
    ws.setActivePanelSection(null);
  } else if (pane === 'activity') {
    ws.setActivityPanelOpen(false);
  } else {
    dropHeldColumn();
    ws.setContextPanelOpen(false);
  }
}

/**
 * The side panes' rules (#2101). Tablet: drawers, one at a time (the newest), the Abi pane gives
 * back no column, and a navigation closes the Abi and Activity drawers (the dock closes the
 * column's: it knows the navigations it started). Wider: the older panes close when the content
 * would be left under `CONTENT_MIN_WIDTH`. Run on store and window changes, not on renders.
 */
export function useShellPanes(): { tablet: boolean; column: SidebarSection | null } {
  const tablet = useIsTabletShell();
  const isMobile = useIsMobile();
  const pathname = usePathname();
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const storedColumn = useWorkspaceStore((s) => s.activePanelSection);
  const column = panelSectionOnPage(storedColumn, pathname, workspaceId);
  const order = useRef<ShellPane[]>([]);

  useEffect(() => {
    if (isMobile) return;
    const apply = () => {
      const ws = useWorkspaceStore.getState();
      const open = {
        column: panelSectionOnPage(ws.activePanelSection, pathname, ws.currentWorkspaceId) !== null,
        activity: ws.activityPanelOpen,
        ai: ws.contextPanelOpen,
      };
      order.current = nextPaneOrder(order.current, open);
      if (tablet) {
        if (open.ai) dropHeldColumn();
        order.current.slice(1).forEach(closeShellPane);
        return;
      }
      const widths = { column: ws.sectionPanelWidth, activity: ACTIVITY_PANE_WIDTH, ai: ws.aiPaneWidth };
      panesToClose(order.current, widths, window.innerWidth - ws.dockWidth).forEach(closeShellPane);
    };
    apply();
    const unsubscribe = useWorkspaceStore.subscribe(apply);
    window.addEventListener('resize', apply);
    return () => {
      unsubscribe();
      window.removeEventListener('resize', apply);
    };
  }, [tablet, isMobile, pathname]);

  // After the page's own effects: a pane a page opens on arrival stays closed on a tablet.
  useEffect(() => {
    if (!isTabletShellViewport()) return;
    const ws = useWorkspaceStore.getState();
    if (ws.contextPanelOpen) closeShellPane('ai');
    if (ws.activityPanelOpen) closeShellPane('activity');
  }, [pathname]);

  return { tablet, column };
}
