import { msg, translate } from '@/i18n/message';
import { getApiUrl } from '@/lib/config';
import { authFetch } from '@/stores/auth';
import type { WorkspaceFeedLayer, WorkspaceMapLayout } from './layouts';

/** Settings → Maps API: workspace layouts and which layouts are hidden. */

export interface WorkspaceLayoutsResponse {
  layouts: WorkspaceMapLayout[];
  hidden: string[];
  colors: Record<string, string>;
  can_edit: boolean;
}

export interface LayoutPreviewFeature {
  type: 'Feature';
  id?: string;
  geometry: { type: 'Point'; coordinates: [number, number] };
  properties: Record<string, unknown>;
}

export interface LayoutPreview {
  errors: string[];
  count: number;
  type?: 'FeatureCollection';
  features: LayoutPreviewFeature[];
}

export function layoutPreviewPinRows(
  preview: LayoutPreview,
  /** The label of a point the query gave none (the page's word for "Point"). */
  unnamed = '',
): { id: string; label: string; lat: number; lng: number; detail?: string }[] {
  return preview.features.map((feature) => {
    const [lng, lat] = feature.geometry.coordinates;
    const props = feature.properties;
    return {
      id: String(feature.id ?? props.id ?? `${lat},${lng}`),
      label: typeof props.label === 'string' ? props.label : unnamed,
      lat,
      lng,
      detail: typeof props.detail === 'string' ? props.detail : undefined,
    };
  });
}

export type LayoutDraft = Omit<WorkspaceMapLayout, 'id'>;

export class LayoutApiError extends Error {
  constructor(message: string, readonly errors: string[] = []) {
    super(message);
  }
}

const base = () => `${getApiUrl()}/api/maps/layouts`;
const ws = (workspaceId: string) => `workspace_id=${encodeURIComponent(workspaceId)}`;

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await authFetch(url, init);
  if (response.ok) return (await response.json()) as T;
  let detail: unknown;
  try {
    detail = ((await response.json()) as { detail?: unknown }).detail;
  } catch {
    detail = undefined;
  }
  if (detail && typeof detail === 'object' && Array.isArray((detail as { errors?: unknown }).errors)) {
    const errors = (detail as { errors: string[] }).errors;
    throw new LayoutApiError(errors.join('\n'), errors);
  }
  throw new LayoutApiError(typeof detail === 'string' ? detail : translate(msg('maps.errors.requestFailed', { status: response.status })));
}

/** Same check as the API's is_nexus_api_path: the session must stay on the API's host. */
function isNexusApiFeedPath(value: string | undefined): value is string {
  return (
    typeof value === 'string'
    && value.startsWith('/api/')
    && !value.includes('//')
    && !value.includes('..')
    && !value.includes('\\')
    && !/\s/.test(value)
    && value.length <= 500
  );
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

export const layoutsApi = {
  list: (workspaceId: string) => request<WorkspaceLayoutsResponse>(`${base()}?${ws(workspaceId)}`),
  save: (workspaceId: string, id: string, draft: LayoutDraft) =>
    request<WorkspaceMapLayout>(`${base()}/${encodeURIComponent(id)}?${ws(workspaceId)}`, json('PUT', draft)),
  remove: (workspaceId: string, id: string) =>
    request<{ message: string }>(`${base()}/${encodeURIComponent(id)}?${ws(workspaceId)}`, { method: 'DELETE' }),
  get: (workspaceId: string, id: string) =>
    request<WorkspaceMapLayout>(`${base()}/${encodeURIComponent(id)}?${ws(workspaceId)}`),
  /** Default pin / group-by-country color; null resets a built-in or graph layer. */
  setColor: (workspaceId: string, id: string, color: string | null) =>
    request<{ colors: Record<string, string> }>(`${base()}/${encodeURIComponent(id)}/color?${ws(workspaceId)}`, json('PUT', { color })),
  /** Switch a whole feed (record, built-in or graph layer) off or on. */
  setFeedHidden: (workspaceId: string, feedId: string, hidden: boolean) =>
    request<{ hidden_feeds: string[] }>(
      `${base()}/${encodeURIComponent(feedId)}/feed-visibility?${ws(workspaceId)}`,
      json('PUT', { hidden }),
    ),
  /** Switch several feeds off or on in one write (bulk). */
  setFeedsHidden: (workspaceId: string, feedIds: string[], hidden: boolean) =>
    request<{ hidden_feeds: string[] }>(
      `${base()}/feed-visibility?${ws(workspaceId)}`,
      json('POST', { ids: feedIds, hidden }),
    ),
  setHidden: (workspaceId: string, id: string, hidden: boolean) =>
    request<{ hidden: string[] }>(`${base()}/${encodeURIComponent(id)}/visibility?${ws(workspaceId)}`, json('PUT', { hidden })),
  preview: (workspaceId: string, draft: LayoutDraft) =>
    request<LayoutPreview>(`${base()}/preview`, json('POST', { ...draft, workspace_id: workspaceId })),
  /**
   * An API feed's own address (`feed_type: geojson_url`), on the Nexus API; null when the record
   * names no path of it. The browser sends the session there, and nowhere else.
   */
  apiFeedUrl: (workspaceId: string, feedUrl: string | undefined): string | null => {
    if (!isNexusApiFeedPath(feedUrl)) return null;
    const url = new URL(`${getApiUrl()}${feedUrl}`);
    url.searchParams.set('workspace_id', workspaceId);
    return url.toString();
  },
  feedUrl: (workspaceId: string, id: string) => `${base()}/${encodeURIComponent(id)}/feed?${ws(workspaceId)}`,
  /** A stored feed logo (`logo_path`); authenticated, load through an object URL. */
  logoUrl: (workspaceId: string, id: string) => `${base()}/${encodeURIComponent(id)}/logo?${ws(workspaceId)}`,
};

export type FeedLayerDraft = Omit<WorkspaceFeedLayer, 'id' | 'system' | 'shared_from'>;

/** Map layers: views on a feed (`/api/maps/feed-layers`). Hide them with layoutsApi.setHidden. */
export const feedLayersApi = {
  /** A stored layer's GeoJSON; `all` skips its feature types (shared object, type picker). */
  dataUrl: (workspaceId: string, id: string, options: { all?: boolean } = {}) =>
    `${getApiUrl()}/api/maps/feed-layers/${encodeURIComponent(id)}/data?${ws(workspaceId)}${
      options.all ? '&all=true' : ''
    }`,
  save: (workspaceId: string, id: string, draft: FeedLayerDraft) =>
    request<WorkspaceFeedLayer>(
      `${getApiUrl()}/api/maps/feed-layers/${encodeURIComponent(id)}?${ws(workspaceId)}`,
      json('PUT', draft),
    ),
  remove: (workspaceId: string, id: string) =>
    request<{ message: string }>(
      `${getApiUrl()}/api/maps/feed-layers/${encodeURIComponent(id)}?${ws(workspaceId)}`,
      { method: 'DELETE' },
    ),
};

export function feedLayerDraft(layer: WorkspaceFeedLayer): FeedLayerDraft {
  const { id: _id, system: _system, shared_from: _shared, ...draft } = layer;
  return draft;
}

export function blankFeedLayout(): LayoutDraft {
  return {
    title: '',
    description: '',
    icon: 'MapPin',
    color: '#2563eb',
    graphs: [],
    order: 100,
    query: '',
    feed_type: 'geojson_url',
    feed_url: '/api/',
    group: 'Custom',
    logo_url: '',
    basemap_id: '',
    meta_label: '',
  };
}

export function blankLayout(): LayoutDraft {
  return {
    title: '',
    description: '',
    icon: 'MapPin',
    color: '#2563eb',
    graphs: [],
    order: 100,
    query: [
      'PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>',
      'PREFIX geo: <http://www.w3.org/2003/01/geo/wgs84_pos#>',
      '',
      '# Project ?label ?lat ?lng (required) and ?uri ?detail ?graph (optional).',
      'SELECT ?uri ?label ?lat ?lng WHERE {',
      '  ?uri rdfs:label ?label ;',
      '       geo:lat ?lat ;',
      '       geo:long ?lng .',
      '}',
    ].join('\n'),
  };
}
