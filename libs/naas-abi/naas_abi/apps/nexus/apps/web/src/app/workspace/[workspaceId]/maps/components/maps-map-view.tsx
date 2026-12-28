'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useNavText } from '@/components/shell/nav-registry';
import { Header } from '@/components/shell/header';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useMapsStore } from '@/stores/maps';
import { MapsAllLayers } from './maps-all-layouts';
import { MapsLayerGeoJsonDebugPanel } from './maps-layer-geojson-debug-panel';
import { MapsMenuBar } from './maps-menu-bar';
import { MapsNewBasemapModal } from './maps-new-basemap-modal';
import { MapsNewLayerModal } from './maps-new-layer-modal';
import { useWorkspaceBasemaps } from '../lib/use-workspace-basemaps';
import { isMapsGeoJsonDebugEnabled } from '../lib/maps-layer-geojson-debug';
import { useMapLayers } from '../lib/use-map-layouts';
import { useMapsLayerParams } from '../lib/use-maps-layer-params';
import { mapsPath } from '../lib/maps-route';
import './maps-components.css';

export function MapsMapView() {
  const t = useTranslations('maps.mapView');
  const nav = useNavText();
  const isMobile = useIsMobile();
  const router = useRouter();
  const searchParams = useSearchParams();
  const [geoJsonLayersOpen, setGeoJsonLayersOpen] = useState(false);
  const { layerIds, hasLayerChoice, defaultLayerIds, workspaceId } = useMapsLayerParams();

  useEffect(() => {
    if (isMapsGeoJsonDebugEnabled(searchParams)) setGeoJsonLayersOpen(true);
  }, [searchParams]);
  const { all, entries, loading, layerGroups, canEdit } = useMapLayers();
  const [newLayerOpen, setNewLayerOpen] = useState(false);
  const [newBasemapOpen, setNewBasemapOpen] = useState(false);

  useEffect(() => {
    if (isMobile || hasLayerChoice || loading) return;
    if (!defaultLayerIds.length) return;
    router.replace(mapsPath(workspaceId, defaultLayerIds));
  }, [isMobile, hasLayerChoice, loading, defaultLayerIds, router, workspaceId]);

  const subtitle = useMemo(() => {
    if (layerIds.length === 0) return t('basemap');
    if (layerIds.length === 1) {
      const entry = entries.find((e) => e.id === layerIds[0]);
      if (!entry) return t('map');
      return entry.feedTitle && entry.feedTitle !== entry.title ? `${entry.feedTitle} · ${entry.title}` : entry.title;
    }
    return t('activeLayers', { count: layerIds.length });
  }, [entries, layerIds, t]);

  const takenLayerIds = useMemo(() => new Set(all.map((entry) => entry.id)), [all]);
  const { allDefs: basemapDefs } = useWorkspaceBasemaps(workspaceId);
  const takenBasemapIds = useMemo(() => new Set(basemapDefs.map((def) => def.id)), [basemapDefs]);

  const menu = (
    <MapsMenuBar
      workspaceId={workspaceId}
      onNewLayer={() => setNewLayerOpen(true)}
      onNewBasemap={() => setNewBasemapOpen(true)}
      onGeoJsonLayers={() => setGeoJsonLayersOpen(true)}
    />
  );

  const onLayerCreated = useCallback(
    (layerId: string) => {
      const next = [...new Set([...layerIds, layerId])];
      router.push(mapsPath(workspaceId, next));
    },
    [layerIds, router, workspaceId],
  );

  return (
    <div className="maps-root">
      <div className="maps-header-gap">
        <Header title={nav.label('maps')} subtitle={subtitle} nav={menu} />
      </div>
      <div className="maps-body">
        <MapsAllLayers layerIds={layerIds} />
        <MapsLayerGeoJsonDebugPanel
          open={geoJsonLayersOpen}
          onClose={() => setGeoJsonLayersOpen(false)}
        />
        {workspaceId ? (
          <>
            <MapsNewLayerModal
              open={newLayerOpen}
              onClose={() => setNewLayerOpen(false)}
              workspaceId={workspaceId}
              takenIds={takenLayerIds}
              layerGroups={layerGroups}
              canEdit={canEdit}
              onCreated={onLayerCreated}
            />
            <MapsNewBasemapModal
              open={newBasemapOpen}
              onClose={() => setNewBasemapOpen(false)}
              workspaceId={workspaceId}
              takenIds={takenBasemapIds}
              onCreated={(basemapId) => {
                useMapsStore.getState().setBasemap(workspaceId, basemapId);
              }}
            />
          </>
        ) : null}
      </div>
    </div>
  );
}
