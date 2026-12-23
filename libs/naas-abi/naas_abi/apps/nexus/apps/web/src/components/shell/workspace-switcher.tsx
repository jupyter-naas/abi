'use client';

import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { useWorkspaceStore } from '@/stores/workspace';
import { dockShowsLabels } from '@/lib/shell-columns';
import { WorkspaceMark, WorkspaceMarkFrame } from './workspace-mark';
import { toggleWorkspacesPanel } from './toggle-workspaces-panel';

/**
 * Workspace mark at the top of the dock. Clicking it opens the Workspaces
 * list in a column to the left of the dock.
 */
export function WorkspaceSwitcher() {
  const tc = useTranslations('common');
  const workspaces = useWorkspaceStore((s) => s.workspaces);
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const dockWidth = useWorkspaceStore((s) => s.dockWidth);
  const activePanelSection = useWorkspaceStore((s) => s.activePanelSection);
  const currentWorkspace = workspaces.find((w) => w.id === currentWorkspaceId);
  const labeled = dockShowsLabels(dockWidth);
  const open = activePanelSection === 'workspaces';

  return (
    <div className="relative flex h-14 w-full shrink-0 items-center justify-center border-b border-border/50">
      <button
        type="button"
        // Closing puts back the column Workspaces covered (e.g. the Events feed).
        onClick={toggleWorkspacesPanel}
        aria-label={tc('workspaces')}
        aria-expanded={open}
        title={tc('workspaces')}
        className={cn(
          'flex h-full w-full items-center outline-none focus-visible:ring-0',
          labeled ? 'gap-3 px-3' : 'justify-center',
        )}
      >
        <WorkspaceMarkFrame
          backgroundColor={
            currentWorkspace?.theme?.logoUrl ? undefined : (currentWorkspace?.theme?.primaryColor || '#22c55e')
          }
          className="h-10 w-10"
        >
          <WorkspaceMark
            name={currentWorkspace?.name}
            icon={currentWorkspace?.icon}
            logoUrl={currentWorkspace?.theme?.logoUrl}
            logoEmoji={currentWorkspace?.theme?.logoEmoji}
            letterClassName="text-sm font-bold text-white"
          />
        </WorkspaceMarkFrame>
        {labeled && (
          <span dir="auto" className="truncate text-sm font-medium text-foreground own-direction">
            {currentWorkspace?.name || 'NEXUS'}
          </span>
        )}
      </button>
    </div>
  );
}
