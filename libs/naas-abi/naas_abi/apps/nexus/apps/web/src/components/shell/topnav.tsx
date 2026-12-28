'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { History, PanelLeft, PanelRight } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { useWorkspaceStore } from '@/stores/workspace';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { TOPNAV_HEIGHT } from '@/lib/shell-columns';
import { NotificationBell } from '@/components/notifications/notification-bell';
import { QuickOpen } from './quick-open';
import { useTopNavContent } from './topnav-content';
import { SECTION_HOME_HREF } from './sidebar/section-labels';
import { useNavText } from './nav-registry';
import { getWorkspacePath } from './sidebar/utils';
import { isWorkspaceHome, panelSectionOnPage, panelSectionToOpen } from './home-route';
import { ShellViewClaimProvider, ShellViewMenu, useShellViewClaims } from './shell-view-menu';

/**
 * The one persistent topnav bar. Mounted once by WorkspaceLayout above the
 * feature column, main content and the AI chat pane — pushed right of the
 * dock, which owns the workspace mark and keeps its own full-height column.
 * Content specific to the current page (app-menu row, page actions) comes
 * from whichever page last called `<Header>`; mobile owns its own chrome
 * via MobileTopBar instead.
 */
export function TopNav() {
  const t = useTranslations('shell.topnav');
  const tc = useTranslations('common');
  const navText = useNavText();
  const isMobile = useIsMobile();
  const { nav, actions } = useTopNavContent();
  const [mounted, setMounted] = useState(false);
  const shellView = useShellViewClaims();

  const sidebarCollapsed = useWorkspaceStore((s) => s.sidebarCollapsed);
  const toggleSidebar = useWorkspaceStore((s) => s.toggleSidebar);
  const contextPanelOpen = useWorkspaceStore((s) => s.contextPanelOpen);
  const toggleContextPanel = useWorkspaceStore((s) => s.toggleContextPanel);
  const activityPanelOpen = useWorkspaceStore((s) => s.activityPanelOpen);
  const toggleActivityPanel = useWorkspaceStore((s) => s.toggleActivityPanel);
  const storedPanelSection = useWorkspaceStore((s) => s.activePanelSection);
  const setActivePanelSection = useWorkspaceStore((s) => s.setActivePanelSection);
  const lastActivePanelSection = useWorkspaceStore((s) => s.lastActivePanelSection);
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const pathname = usePathname();
  // Home is a desk, not a column: no panel there and no toggle to open one.
  const onHome = isWorkspaceHome(pathname, currentWorkspaceId);
  const activePanelSection = panelSectionOnPage(storedPanelSection, pathname, currentWorkspaceId);

  useEffect(() => {
    setMounted(true);
  }, []);

  // Use defaults on server to prevent hydration mismatch
  const sidebarOpen = mounted ? !sidebarCollapsed : true;
  const panelOpen = mounted ? contextPanelOpen : false;
  const activityOpen = mounted ? activityPanelOpen : false;
  const sectionToToggle = panelSectionToOpen(pathname, currentWorkspaceId, lastActivePanelSection);

  // Workspaces sits left of the dock, so its title does not occupy TopNav.
  const sectionTitleOpen = mounted && activePanelSection !== null && activePanelSection !== 'workspaces';
  // Title follows the open column, so Workspaces opened over Events reads Workspaces.
  const panelTitle = activePanelSection ? navText.section(activePanelSection) : '';
  const panelHref =
    activePanelSection && SECTION_HOME_HREF[activePanelSection]
      ? getWorkspacePath(currentWorkspaceId, SECTION_HOME_HREF[activePanelSection])
      : null;

  if (isMobile) return null;

  return (
    <header className="glass-nav relative z-[200] shrink-0 border-b border-border/50">
      <div className="relative flex items-stretch" style={{ height: TOPNAV_HEIGHT }}>
        {/* The panel toggle leads the bar so it stays put whether the
            feature column is open or closed; the section title or the
            page's app menu follows it. */}
        <div className="relative z-10 flex min-w-0 items-center gap-1 pl-2 pr-2">
          {!sidebarOpen && (
            <button
              onClick={toggleSidebar}
              className={cn(
                'flex h-7 w-7 items-center justify-center rounded-md transition-all',
                'hover:bg-muted hover:text-foreground text-muted-foreground'
              )}
              title={t('showDock')}
              aria-label={t('showDock')}
            >
              <PanelLeft size={14} />
            </button>
          )}

          {mounted && !onHome && (
            <button
              type="button"
              onClick={() => setActivePanelSection(activePanelSection ? null : sectionToToggle)}
              className={cn(
                'flex h-7 w-7 shrink-0 items-center justify-center rounded-md transition-all',
                'hover:bg-muted hover:text-foreground',
                activePanelSection ? 'text-foreground' : 'text-muted-foreground'
              )}
              title={activePanelSection ? t('closePanel') : t('openPanel')}
              aria-label={activePanelSection ? t('closePanel') : t('openPanel')}
              aria-pressed={Boolean(activePanelSection)}
            >
              <PanelLeft size={14} />
            </button>
          )}

          {/* The app menu bar belongs to the page: it shows whether or not the
              panel is open. Without one, an open panel shows its title. */}
          {mounted && nav ? (
            <div className="ms-1 flex min-w-0 items-center" data-testid="app-menu-bar">
              <ShellViewClaimProvider value={shellView.claim}>{nav}</ShellViewClaimProvider>
            </div>
          ) : sectionTitleOpen && panelHref ? (
            <Link
              href={panelHref}
              data-testid="section-panel-title"
              className="ms-1 truncate text-sm font-semibold hover:text-workspace-accent"
            >
              {panelTitle}
            </Link>
          ) : sectionTitleOpen ? (
            <span data-testid="section-panel-title" className="ms-1 truncate text-sm font-semibold">
              {panelTitle}
            </span>
          ) : null}

          {/* View holds the person's own choices on every page: here when the page's
              menu bar has no View menu to take them (shell-view-menu.tsx). */}
          {mounted && !shellView.claimed && <ShellViewMenu />}
        </div>

        {/* Below xl the bar is too narrow for the centred workspace title to
            clear the menu bar and actions, so it is hidden rather than overlap. */}
        <div className="pointer-events-none absolute inset-0 hidden items-center justify-center px-8 xl:flex">
          <div className="pointer-events-auto w-full max-w-[32rem]">
            <QuickOpen />
          </div>
        </div>

        <div className="relative z-10 ms-auto flex items-center gap-1 pe-4">
          {actions}

          {mounted && <NotificationBell placement="desktop" />}

          <button
            type="button"
            onClick={toggleActivityPanel}
            className={cn(
              'flex h-7 w-7 items-center justify-center rounded-md transition-all',
              'hover:bg-muted hover:text-foreground',
              activityOpen ? 'bg-muted text-foreground' : 'text-muted-foreground'
            )}
            title={tc('activity')}
            aria-label={t('toggleActivity')}
            aria-pressed={activityOpen}
          >
            <History size={14} />
          </button>

          <button
            type="button"
            onClick={toggleContextPanel}
            className={cn(
              'flex h-7 w-7 items-center justify-center rounded-md transition-all',
              'hover:bg-muted hover:text-foreground',
              panelOpen ? 'bg-muted text-foreground' : 'text-muted-foreground'
            )}
            title={t('toggleChatShortcut')}
            aria-label={t('toggleChat')}
            aria-pressed={panelOpen}
          >
            <PanelRight size={14} />
          </button>
        </div>
      </div>
    </header>
  );
}
