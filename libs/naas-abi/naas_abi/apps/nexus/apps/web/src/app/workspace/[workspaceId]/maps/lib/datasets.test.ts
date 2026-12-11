import { describe, expect, it } from 'vitest';

import {
  getMapsDataset,
  getMapsDatasetsByGroup,
  isMapsDatasetId,
  isNexusApiPath,
  mapsApiFeedUrl,
  MAPS_DATASETS,
  MAPS_PUBLIC_FEEDS,
} from './datasets';
import { CONFLICT_SITES } from './conflict-sites';

const ENVIRONMENT_IDS = [
  'gdacs',
  'earthquakes',
  'wildfires',
  'volcanoes',
  'tropical-storms',
  'nws-alerts',
  'eonet-all',
  'temperature',
  'openaq',
] as const;

const SIGINT_IDS = ['flights', 'ais', 'iss'] as const;

const SITUATION_IDS = ['conflict', 'gulf-strikes', 'news'] as const;

const BUILTIN_IDS = [...ENVIRONMENT_IDS, ...SIGINT_IDS, ...SITUATION_IDS] as const;

describe('MAPS_DATASETS taxonomy', () => {
  it('groups built-in layers by Environment, SIGINT, and Situation', () => {
    expect(getMapsDatasetsByGroup('Environment').map((d) => d.id)).toEqual([...ENVIRONMENT_IDS]);
    expect(getMapsDatasetsByGroup('SIGINT').map((d) => d.id)).toEqual([...SIGINT_IDS]);
    expect(getMapsDatasetsByGroup('situation').map((d) => d.id)).toEqual([...SITUATION_IDS]);
    expect(getMapsDatasetsByGroup('Custom')).toEqual([]);
  });

  it('includes every built-in id once (Custom empty upstream)', () => {
    const ids = MAPS_DATASETS.filter((d) => d.group !== 'Custom').map((d) => d.id);
    expect([...ids].sort()).toEqual([...BUILTIN_IDS].sort());
  });

  it('registers every dataset id', () => {
    for (const dataset of MAPS_DATASETS) {
      expect(isMapsDatasetId(dataset.id)).toBe(true);
    }
    expect(isMapsDatasetId('not-a-dataset')).toBe(false);
    expect(MAPS_DATASETS.filter((d) => d.group !== 'Custom')).toHaveLength(BUILTIN_IDS.length);
  });
});

describe('getMapsDataset', () => {
  it('returns a built-in dataset', () => {
    expect(getMapsDataset('iss')?.title).toBe('ISS');
  });
});

describe('MAPS_PUBLIC_FEEDS', () => {
  it('maps conflict to static list size', () => {
    expect(getMapsDataset('conflict')).toBeTruthy();
    expect(CONFLICT_SITES.length).toBeGreaterThan(0);
  });

  it('exposes proxy routes for upstream feeds', () => {
    expect(MAPS_PUBLIC_FEEDS.firms).toBe('/api/maps/firms');
    expect(MAPS_PUBLIC_FEEDS.earthquakes).toMatch(/earthquake|usgs/i);
    expect(MAPS_PUBLIC_FEEDS.gdacs).toBe('/api/maps/gdacs');
    expect(MAPS_PUBLIC_FEEDS.openaq).toBe('/api/maps/openaq');
    expect(MAPS_PUBLIC_FEEDS.nwsAlerts).toBe('/api/maps/nws');
    expect(MAPS_PUBLIC_FEEDS.tropicalStorms).toBe('/api/maps/nhc');
    expect(MAPS_PUBLIC_FEEDS.flights).toBe('/api/maps/flights');
    expect(MAPS_PUBLIC_FEEDS.gulfStrikes).toBe('/api/maps/gulf-strikes');
    expect(MAPS_PUBLIC_FEEDS.news).toBe('/api/maps/news');
    expect(MAPS_PUBLIC_FEEDS.ais).toBe('/api/maps/ais');
    expect(MAPS_PUBLIC_FEEDS.iss).toBe('/api/maps/iss');
  });

  it('reads an API feed from its feed_url on the Nexus API, for the workspace', () => {
    expect(mapsApiFeedUrl('/api/maps/feeds/acme', 'ws 1', 'https://api.test')).toBe(
      'https://api.test/api/maps/feeds/acme?workspace_id=ws+1',
    );
    expect(mapsApiFeedUrl('/api/x?kind=a', 'ws-1')).toBe('/api/x?kind=a&workspace_id=ws-1');
  });

  it('refuses a feed_url that leaves the API once decoded', () => {
    for (const bad of [
      'https://evil.example/x',
      '//evil.example/x',
      '/api/../admin',
      '/api/%2e%2e/admin',
      '/api/%252e%252e/admin',
      '/api/%2f%2fevil.example',
      '/api/x%20y',
      '/api/%E0%A4%A',
      '/api/%zz/x',
      '/api/x%25zz',
      undefined,
    ]) {
      expect(isNexusApiPath(bad)).toBe(false);
      expect(mapsApiFeedUrl(bad, 'ws-1')).toBeNull();
    }
  });

  it('checks the path alone, as the API does: a query keeps its own encoding', () => {
    for (const good of [
      '/api/maps/feeds/energy.geojson?name=a%2Db',
      '/api/x?city=New%20York',
      '/api/x?next=//a/../b',
      '/api/caf%C3%A9',
      '/api/%FF',
    ]) {
      expect(isNexusApiPath(good)).toBe(true);
    }
  });
});
