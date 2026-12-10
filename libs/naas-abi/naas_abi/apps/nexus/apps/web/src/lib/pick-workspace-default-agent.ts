import type { FeatureKey } from '@/lib/feature-access';
import { isFeatureOfficeAgent, isNexusAbiAgent } from '@/lib/feature-office-agents';

/** Workspace default, then Abi, then the first agent listed.
 *
 * The API lists exactly the agents the caller may use, so every one listed is
 * usable. Abi only fills in when the workspace has no default: a workspace that
 * defaults to another orchestrator keeps it. A stale picker id from another
 * workspace must not be the fallback.
 */
export function pickWorkspaceDefaultAgent<
  T extends { isDefault?: boolean; class_name?: string | null },
>(agents: T[]): T | undefined {
  const defaultAgent = agents.find((a) => a.isDefault);
  if (defaultAgent) return defaultAgent;
  const abi = agents.find((a) => isNexusAbiAgent(a));
  if (abi) return abi;
  return agents[0];
}

type OfficeAgent = {
  isDefault?: boolean;
  name?: string;
  class_name?: string | null;
};

/** The office agent of a feature section, when listed, or undefined. No default fallback. */
export function pickFeatureOfficeAgent<T extends OfficeAgent>(
  agents: T[],
  feature: FeatureKey | null | undefined,
): T | undefined {
  if (!feature) return undefined;
  return agents.find((agent) => isFeatureOfficeAgent(agent, feature));
}

/** Right-pane agent for a route: the feature's office agent when the
 * workspace listed it, else the workspace default (Abi if there is none).
 *
 * Home, Chat, and routes with no office agent resolve to the default.
 */
export function pickFeaturePaneAgent<T extends OfficeAgent>(
  agents: T[],
  feature: FeatureKey | null | undefined,
): T | undefined {
  return pickFeatureOfficeAgent(agents, feature) ?? pickWorkspaceDefaultAgent(agents);
}

/** Nexus Slides when the workspace listed it, else the workspace default.
 *
 * The slides pane binds the office agent that owns write_slides_* tools.
 * Hardcoding Abi is wrong. Pinning the orchestrator is also wrong: that
 * agent does not have those tools and will not write the deck.
 */
export function pickSlidesOfficeAgent<T extends OfficeAgent>(agents: T[]): T | undefined {
  return pickFeaturePaneAgent(agents, 'slides');
}

/** Right-pane office bind: Sheets/Documents/Slides on that surface, else default. */
export function pickPaneOfficeAgent<T extends OfficeAgent>(
  agents: T[],
  surface: { onSlides?: boolean; onDocuments?: boolean; onSheets?: boolean },
): T | undefined {
  if (surface.onSheets) return pickFeaturePaneAgent(agents, 'sheets');
  if (surface.onDocuments) return pickFeaturePaneAgent(agents, 'documents');
  if (surface.onSlides) return pickSlidesOfficeAgent(agents);
  return pickWorkspaceDefaultAgent(agents);
}

/** Office surface from the route segment, not leftover store slugs or slug text. */
export function officeSurfaceFromPath(pathname: string | null | undefined): {
  onSlides: boolean;
  onDocuments: boolean;
  onSheets: boolean;
} {
  const parts = (pathname || '').split(/[?#]/)[0].split('/').filter(Boolean);
  const workspaceIndex = parts.indexOf('workspace');
  const feature = workspaceIndex >= 0 ? parts[workspaceIndex + 2] : '';
  return {
    onSlides: feature === 'slides',
    onDocuments: feature === 'documents',
    onSheets: feature === 'sheets',
  };
}
