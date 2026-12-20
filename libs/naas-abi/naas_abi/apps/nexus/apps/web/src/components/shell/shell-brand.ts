import type { Workspace } from '@/stores/workspace';

/** A workspace without colors of its own: Nexus's green. */
const DEFAULT_WORKSPACE_COLOR = '#22c55e';

/**
 * The colors the workspace shell paints (`--primary`, `--accent`, `--workspace-*`), or null while
 * the workspace is not known (#2063): the shell then shows before the workspaces are read and keeps
 * the platform's colors (the tenant's, painted before the app runs), never Nexus's own green.
 */
export function shellBrandColors(workspace: Workspace | undefined): { primary: string; accent: string } | null {
  if (!workspace) return null;
  const primary = workspace.theme?.primaryColor || DEFAULT_WORKSPACE_COLOR;
  return { primary, accent: workspace.theme?.accentColor || primary };
}
