import { describe, expect, it } from 'vitest';

import type { WorkspaceBasemap } from './basemaps-api';
import { MAPS_PREFS_VERSION, chosenBasemapOf, migrateMapsPrefs } from './maps-basemap-choice';
import { basemapDefFromApi } from './maps-basemaps';
import { resolveMapsFeedBasemapId } from './maps-effective-basemap';

function api(id: string): WorkspaceBasemap {
  return {
    id,
    title: id,
    category: 'standard',
    order: 100,
    renderer: { kind: 'countries' },
    system: true,
    preview_content_type: null,
    preview_version: 0,
  };
}

const DEFS = ['openstreetmap', 'natural-earth', 'esri-imagery', 'brand-countries'].map((id) =>
  basemapDefFromApi(api(id)),
);

describe('migrateMapsPrefs', () => {
  it('drops the single basemap kept for every workspace by version 0', () => {
    const migrated = migrateMapsPrefs({ basemapId: 'esri-imagery', groupBy: 'layer' }, 0);
    expect(migrated).toEqual({ basemapByWorkspace: {}, groupBy: 'layer' });
    expect('basemapId' in migrated).toBe(false);
  });

  it('keeps the per-workspace choices of the current version, valid ones only', () => {
    const migrated = migrateMapsPrefs(
      { basemapByWorkspace: { 'ws-a': 'natural-earth', 'ws-b': '', 'ws-c': 3 }, groupBy: 'feed' },
      MAPS_PREFS_VERSION,
    );
    expect(migrated).toEqual({ basemapByWorkspace: { 'ws-a': 'natural-earth' }, groupBy: 'feed' });
  });

  it('survives missing or malformed storage', () => {
    expect(migrateMapsPrefs(undefined, 0)).toEqual({ basemapByWorkspace: {} });
    expect(migrateMapsPrefs('nonsense', 0)).toEqual({ basemapByWorkspace: {} });
  });
});

describe('chosenBasemapOf', () => {
  const choices = { 'ws-a': 'esri-imagery' };

  it('is the pick of that workspace only', () => {
    expect(chosenBasemapOf(choices, 'ws-a')).toBe('esri-imagery');
    expect(chosenBasemapOf(choices, 'ws-b')).toBeUndefined();
    expect(chosenBasemapOf(choices, null)).toBeUndefined();
  });
});

describe('resolveMapsFeedBasemapId per workspace', () => {
  const choices = { 'ws-a': 'esri-imagery' };
  const resolve = (workspaceId: string, defaultBasemapId: string, layerIds: string[] = []) =>
    resolveMapsFeedBasemapId({
      layerIds,
      workspaceId,
      chosenBasemapId: chosenBasemapOf(choices, workspaceId),
      basemapDefs: DEFS,
      defaultBasemapId,
    });

  it('opens a workspace with no pick on its catalog default', () => {
    expect(resolve('ws-b', 'brand-countries')).toBe('brand-countries');
    expect(resolve('ws-b', 'openstreetmap')).toBe('openstreetmap');
  });

  it('keeps a pick in its own workspace, whatever the default', () => {
    expect(resolve('ws-a', 'brand-countries')).toBe('esri-imagery');
  });

  it('falls back to the catalog default when the pick is gone', () => {
    expect(
      resolveMapsFeedBasemapId({
        layerIds: [],
        workspaceId: 'ws-a',
        chosenBasemapId: 'removed',
        basemapDefs: DEFS,
        defaultBasemapId: 'natural-earth',
      }),
    ).toBe('natural-earth');
  });

  it('lets the single shown layer’s basemap win over the pick and the default', () => {
    const entries = [{ id: 'offices', basemapId: 'natural-earth' }];
    const args = { workspaceId: 'ws-a', basemapDefs: DEFS, defaultBasemapId: 'brand-countries', entries };
    expect(resolveMapsFeedBasemapId({ ...args, layerIds: ['offices'], chosenBasemapId: 'esri-imagery' })).toBe(
      'natural-earth',
    );
    expect(
      resolveMapsFeedBasemapId({ ...args, layerIds: ['offices', 'sites'], chosenBasemapId: 'esri-imagery' }),
    ).toBe('esri-imagery');
  });
});
