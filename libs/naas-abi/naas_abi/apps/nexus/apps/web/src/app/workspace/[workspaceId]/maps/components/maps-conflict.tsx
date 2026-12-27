'use client';

import { useTranslations } from 'next-intl';
import { msg, translate, useText } from '@/i18n/message';
import { CONFLICT_SEVERITY_COLOR, CONFLICT_SITES, conflictSiteText } from '../lib/conflict-sites';
import { mapsDatasetTitle } from '../lib/datasets';
import { conflictFeedLegend } from '../lib/maps-layer-feed-legends';
import type { MapsPinMarker } from '../lib/leaflet-map';
import { MapsFeedCanvas } from './maps-feed-canvas';

export async function fetchPins(_signal: AbortSignal): Promise<MapsPinMarker[]> {
  return CONFLICT_SITES.map((site) => ({
    id: site.id,
    lat: site.lat,
    lng: site.lng,
    label: translate(conflictSiteText(site.id, 'name')),
    detail: translate(
      msg('maps.conflict.detail', {
        severity: site.severity,
        country: translate(conflictSiteText(site.id, 'country')),
        type: site.type,
      }),
    ),
    color: CONFLICT_SEVERITY_COLOR[site.severity],
    size: site.severity === 'critical' ? 12 : site.severity === 'high' ? 10 : 8,
  }));
}

export function MapsConflict() {
  const t = useTranslations('maps.conflict');
  const text = useText();
  return (
    <MapsFeedCanvas
      title={text(mapsDatasetTitle('conflict'))}
      loadingLabel={t('loading')}
      readyMeta={(count) => t('readyMeta', { count })}
      emptyTitle={t('emptyTitle')}
      emptyBody={t('emptyBody')}
      fetchPins={fetchPins}
      fitMaxZoom={5}
      legendLayerId="conflict"
      legend={conflictFeedLegend()}
    />
  );
}
