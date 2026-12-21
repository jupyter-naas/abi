import { msg, translate, type Text } from '@/i18n/message';
import { getApiUrl } from '@/lib/config';
import { authFetch } from '@/stores/auth';
import { LayoutApiError } from './layouts-api';

/**
 * Settings → Maps → Access (`/api/maps/permissions`): which workspaces may use
 * a deployment layer / basemap, or a custom one this workspace shares. Each
 * workspace's offer says it ("<W> access", its Maps part): a change is written
 * into the offer of each workspace it touches, as the caller (403 for one IAM
 * does not let them change, 409 for one whose access policy is no allow-list yet).
 */

export type MapsItemKind = 'layout' | 'basemap';

export interface MapsAccessItem {
  kind: MapsItemKind;
  item_id: string;
  title: string;
  /** '' for a deployment item, else the owning workspace id. */
  owner: string;
  editable: boolean;
  all_workspaces: boolean;
  workspace_ids: string[];
}

export interface MapsPermissionsResponse {
  superadmin: boolean;
  /** Workspaces the current user may grant to. */
  workspaces: { id: string; name: string }[];
  items: MapsAccessItem[];
}

/** One kind's mode (`GET /api/maps/permissions/mode`): every deployment item given (the ones
 *  added later too), or those named; `used`: the deployment items the workspace uses now. */
export interface MapsKindMode {
  every: boolean;
  used: string[];
  seeds: string[];
}

export interface MapsAccessMode {
  workspace_id: string;
  layout: MapsKindMode;
  basemap: MapsKindMode;
}

/** The answer when the workspace's access policy is no allow-list yet: no mode to read. */
export const NOT_AN_OFFER_STATUS = 409;

const base = () => `${getApiUrl()}/api/maps/permissions`;
const ws = (workspaceId: string) => `workspace_id=${encodeURIComponent(workspaceId)}`;

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await authFetch(url, init);
  if (response.ok) return (await response.json()) as T;
  throw await failure(response);
}

/** The error a refused answer says (its `detail`, or its `errors`). */
async function failure(response: Response): Promise<LayoutApiError> {
  let detail: unknown;
  try {
    detail = ((await response.json()) as { detail?: unknown }).detail;
  } catch {
    detail = undefined;
  }
  if (detail && typeof detail === 'object' && Array.isArray((detail as { errors?: unknown }).errors)) {
    const errors = (detail as { errors: string[] }).errors;
    return new LayoutApiError(errors.join('\n'), errors);
  }
  return new LayoutApiError(typeof detail === 'string' ? detail : translate(msg('maps.errors.requestFailed', { status: response.status })));
}

export const mapsPermissionsApi = {
  list: (workspaceId: string) => request<MapsPermissionsResponse>(`${base()}?${ws(workspaceId)}`),
  /** Null when the workspace's access policy is no allow-list yet (409). */
  mode: async (workspaceId: string): Promise<MapsAccessMode | null> => {
    const response = await authFetch(`${base()}/mode?${ws(workspaceId)}`);
    if (response.status === NOT_AN_OFFER_STATUS) return null;
    if (!response.ok) throw await failure(response);
    return (await response.json()) as MapsAccessMode;
  },
  /** Every deployment item of `kind` (giving: the platform admin's), or those used now, by name
   *  (narrowing: a workspace admin may). */
  setMode: (workspaceId: string, kind: MapsItemKind, every: boolean) =>
    request<MapsAccessMode>(`${base()}/mode?${ws(workspaceId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind, every }),
    }),
  update: (
    workspaceId: string,
    kind: MapsItemKind,
    itemId: string,
    grant: { all_workspaces: boolean; workspace_ids: string[] },
  ) =>
    request<MapsAccessItem>(`${base()}/${kind}/${encodeURIComponent(itemId)}?${ws(workspaceId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(grant),
    }),
};

/** One-line summary for the Access column, in the page's language (names as the API gives them). */
export function accessSummaryText(
  item: Pick<MapsAccessItem, 'owner' | 'all_workspaces' | 'workspace_ids'>,
  names: ReadonlyMap<string, string>,
): Text {
  if (item.all_workspaces) return msg('maps.access.summary.all');
  const ids = item.workspace_ids.filter((id) => id !== item.owner);
  const label = (id: string) => names.get(id) ?? id;
  if (item.owner) {
    if (ids.length === 0) return msg('maps.access.summary.thisOnly');
    return ids.length === 1
      ? msg('maps.access.summary.sharedWith', { name: label(ids[0]!) })
      : msg('maps.access.summary.sharedWithCount', { count: ids.length });
  }
  if (ids.length === 0) return msg('maps.access.summary.none');
  return ids.length <= 2 ? ids.map(label).join(', ') : msg('maps.access.summary.count', { count: ids.length });
}

/**
 * One-line summary for the Access column, in English.
 * @deprecated Settings › Maps still reads it (S5 moves to `accessSummaryText`); the English stays
 * until then.
 */
export function accessSummary(
  item: Pick<MapsAccessItem, 'owner' | 'all_workspaces' | 'workspace_ids'>,
  names: ReadonlyMap<string, string>,
): string {
  if (item.all_workspaces) return 'All workspaces';
  const ids = item.workspace_ids.filter((id) => id !== item.owner);
  const label = (id: string) => names.get(id) ?? id;
  if (item.owner) {
    if (ids.length === 0) return 'This workspace only';
    return ids.length === 1 ? `Shared with ${label(ids[0]!)}` : `Shared with ${ids.length} workspaces`;
  }
  if (ids.length === 0) return 'No workspace';
  return ids.length <= 2 ? ids.map(label).join(', ') : `${ids.length} workspaces`;
}
