import { msg, type Message } from '@/i18n/message';

export type MapsBuiltinDatasetId =
  | 'earthquakes'
  | 'wildfires'
  | 'temperature'
  | 'gdacs'
  | 'eonet-all'
  | 'openaq'
  | 'nws-alerts'
  | 'tropical-storms'
  | 'volcanoes'
  | 'flights'
  | 'conflict'
  | 'gulf-strikes'
  | 'news'
  | 'ais'
  | 'iss';

/**
 * A built-in id, or the id of a workspace layer record (Settings → Maps).
 * `string & {}` keeps autocomplete for the built-ins.
 */
export type MapsDatasetId = MapsBuiltinDatasetId | (string & {});

export interface MapsDataset {
  id: MapsDatasetId;
  title: string;
  description: string;
  /** Sidebar group label (see maps-layer-groups.ts). */
  group: string;
  /** Lucide icon key (see mapsIconMap). */
  icon: string;
  /** Sort order within a group (lower first). */
  order: number;
  /** Optional brand logo for sidebar and legend (HTTPS or /api/…). */
  layerLogoUrl?: string;
}

/** A built-in layer: its texts are in the catalog (`mapsDatasetTitle`, `mapsDatasetDescription`). */
export interface MapsBuiltinDataset extends Omit<MapsDataset, 'id' | 'title' | 'description'> {
  id: MapsBuiltinDatasetId;
}

/**
 * Built-in Maps data layers. The basemap is separate (see maps-basemaps.ts).
 *
 * Product-specific layers are not hard-coded here: deployments seed layer
 * records server-side (services/maps/seeds.py) and admins manage them in
 * Settings → Maps.
 *
 * World Situation Room (marketplace alpha) is a legacy demo for these feeds.
 * Do not import from naas_abi_marketplace/.../wsr. Prefer Maps API routes under
 * /api/maps/ for CORS / User-Agent proxies.
 */
const MAPS_BUILTIN_DATASETS: readonly MapsBuiltinDataset[] = [
  {
    id: 'earthquakes',
    group: 'Environment',
    icon: 'Activity',
    order: 2,
  },
  {
    id: 'wildfires',
    group: 'Environment',
    icon: 'Flame',
    order: 3,
  },
  {
    id: 'temperature',
    group: 'Environment',
    icon: 'Thermometer',
    order: 8,
  },
  {
    id: 'gdacs',
    group: 'Environment',
    icon: 'AlertTriangle',
    order: 1,
  },
  {
    id: 'eonet-all',
    group: 'Environment',
    icon: 'Sparkles',
    order: 7,
  },
  {
    id: 'openaq',
    group: 'Environment',
    icon: 'Wind',
    order: 9,
  },
  {
    id: 'nws-alerts',
    group: 'Environment',
    icon: 'Bell',
    order: 6,
  },
  {
    id: 'tropical-storms',
    group: 'Environment',
    icon: 'CloudLightning',
    order: 5,
  },
  {
    id: 'volcanoes',
    group: 'Environment',
    icon: 'Mountain',
    order: 4,
  },
  {
    id: 'flights',
    group: 'SIGINT',
    icon: 'Plane',
    order: 1,
  },
  {
    id: 'conflict',
    group: 'Situation',
    icon: 'Crosshair',
    order: 1,
  },
  {
    id: 'gulf-strikes',
    group: 'Situation',
    icon: 'Rocket',
    order: 2,
  },
  {
    id: 'news',
    group: 'Situation',
    icon: 'Newspaper',
    order: 3,
  },
  {
    id: 'ais',
    group: 'SIGINT',
    icon: 'Ship',
    order: 2,
  },
  {
    id: 'iss',
    group: 'SIGINT',
    icon: 'Satellite',
    order: 3,
  },
];

/**
 * Built-in feeds drawn by this app; layer records come from `/api/maps/catalog`.
 * Their title and description are messages of the catalog (`mapsDatasetTitle`),
 * read by the sidebar and by search on every page (`shell.sidebar.maps.layers`).
 */
export const MAPS_DATASETS: readonly MapsBuiltinDataset[] = MAPS_BUILTIN_DATASETS;

export function mapsDatasetTitle(id: MapsBuiltinDatasetId): Message {
  return msg(`shell.sidebar.maps.layers.${id}.title`);
}

export function mapsDatasetDescription(id: MapsBuiltinDatasetId): Message {
  return msg(`shell.sidebar.maps.layers.${id}.description`);
}

/** The built-in layers with their title and description in the page's language. */
export function mapsDatasets(text: (message: Message) => string): MapsDataset[] {
  return MAPS_BUILTIN_DATASETS.map((dataset) => ({
    ...dataset,
    title: text(mapsDatasetTitle(dataset.id)),
    description: text(mapsDatasetDescription(dataset.id)),
  }));
}

/**
 * Public feed URLs and Maps-owned API proxies.
 * Prefer /api/maps/* when the upstream needs CORS, User-Agent, or a secret.
 */
export const MAPS_PUBLIC_FEEDS = {
  earthquakes:
    'https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson',
  wildfires:
    'https://eonet.gsfc.nasa.gov/api/v3/events?category=wildfires&status=open&days=7',
  eonetAll:
    'https://eonet.gsfc.nasa.gov/api/v3/events?status=open&days=30',
  volcanoes:
    'https://eonet.gsfc.nasa.gov/api/v3/events?category=volcanoes&status=open&days=90',
  /** FIRMS WMS proxy; enabled only when FIRMS_MAP_KEY is set on nexus-web. */
  firms: '/api/maps/firms',
  temperature: 'https://api.open-meteo.com/v1/forecast',
  gdacs: '/api/maps/gdacs',
  openaq: '/api/maps/openaq',
  nwsAlerts: '/api/maps/nws',
  tropicalStorms: '/api/maps/nhc',
  flights: '/api/maps/flights',
  gulfStrikes: '/api/maps/gulf-strikes',
  news: '/api/maps/news',
  ais: '/api/maps/ais',
  iss: '/api/maps/iss',
} as const;

/** Authed proxy for a feed layer record (`feed_type: geojson_url`, see app/api/maps/custom). */
export function mapsCustomFeedUrl(datasetId: string, workspaceId: string): string {
  const query = new URLSearchParams({ workspace_id: workspaceId });
  return `/api/maps/custom/${encodeURIComponent(datasetId)}?${query.toString()}`;
}

export function getMapsDatasetsByGroup(group: string): MapsBuiltinDataset[] {
  const key = group.trim().toLowerCase();
  return MAPS_DATASETS.filter((d) => d.group.toLowerCase() === key).sort(
    (a, b) => a.order - b.order,
  );
}

export function getMapsDataset(id: string | null | undefined): MapsBuiltinDataset | null {
  if (!id) return null;
  return MAPS_DATASETS.find((d) => d.id === id) ?? null;
}

export function isMapsDatasetId(id: string): id is MapsBuiltinDatasetId {
  return MAPS_DATASETS.some((d) => d.id === id);
}

/** GCP us-central1 (Council Bluffs, Iowa), abi-naas-app. */
export const GCP_PRESENCE_PIN = {
  id: 'gcp',
  lat: 41.2619,
  lng: -95.8608,
  label: 'GCP · abi-naas-app · us-central1-a',
} as const;

export const MOBILE_GEO_STORAGE_KEY = 'nexus-maps-mobile-geo';
