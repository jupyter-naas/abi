/**
 * The page inside Nexus. Nexus opens a bundled app sandboxed, on its API's
 * origin, at /app-module/<grant>/<module>/<app>/..., with ?workspace=<id>:
 * the page reads both from its own URL and never from the window that frames
 * it (a sandboxed page cannot). The grant is its credential for the API paths
 * its manifest declares (api_paths), and nowhere else.
 */

const GRANT_IN_PATH = /^\/app-module\/([^/]+)\//;

function nexusGrant() {
  const match = GRANT_IN_PATH.exec(window.location.pathname);
  return match ? decodeURIComponent(match[1]) : null;
}

export function nexusWorkspaceId() {
  return new URLSearchParams(window.location.search).get("workspace") || null;
}

export function nexusAuthHeaders() {
  const grant = nexusGrant();
  return grant ? { Authorization: `Bearer ${grant}` } : {};
}

export function isBundledInNexus() {
  return nexusGrant() !== null || window.location.pathname.startsWith("/app-html/");
}

/** A cockpit API URL, with the workspace the cockpit is opened in. */
export function cockpitUrl(path) {
  const workspaceId = nexusWorkspaceId();
  if (!workspaceId) return path;
  const sep = path.includes("?") ? "&" : "?";
  return `${path}${sep}workspace_id=${encodeURIComponent(workspaceId)}`;
}

/** fetch() for the cockpit API, as the signed-in Nexus user. */
export function cockpitFetch(path) {
  return fetch(cockpitUrl(path), { headers: nexusAuthHeaders() });
}
