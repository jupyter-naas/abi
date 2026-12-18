/**
 * Which basemap a workspace's map opens on, in this browser.
 *
 * The user's pick on the map is kept per workspace (`basemapByWorkspace` in the
 * persisted `nexus-maps` store). A workspace where the user picked nothing opens
 * on the catalog's `default_basemap_id`: the workspace default set in Settings →
 * Maps, else the deployment's.
 */

/** Version of the persisted `nexus-maps` preferences. */
export const MAPS_PREFS_VERSION = 1;

/** The basemap the user picked in that workspace, if any. */
export function chosenBasemapOf(
  basemapByWorkspace: Readonly<Record<string, string>>,
  workspaceId: string | null | undefined,
): string | undefined {
  return (workspaceId && basemapByWorkspace[workspaceId]) || undefined;
}

/**
 * Older preferences, to the current shape. Version 0 kept one `basemapId` for
 * every workspace: it is dropped, so each workspace opens on its own default.
 */
export function migrateMapsPrefs(
  persisted: unknown,
  version: number,
): { basemapByWorkspace: Record<string, string>; [key: string]: unknown } {
  const prefs = (persisted && typeof persisted === 'object' ? persisted : {}) as Record<string, unknown>;
  const { basemapId: _dropped, basemapByWorkspace: kept, ...rest } = prefs;
  const basemapByWorkspace: Record<string, string> = {};
  if (version >= 1 && kept && typeof kept === 'object') {
    for (const [workspaceId, id] of Object.entries(kept as Record<string, unknown>)) {
      if (typeof id === 'string' && id) basemapByWorkspace[workspaceId] = id;
    }
  }
  return { ...rest, basemapByWorkspace };
}
