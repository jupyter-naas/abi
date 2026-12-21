'use client';

import { useTranslations } from 'next-intl';

import { MAPS_PUBLIC_FEEDS } from '../lib/datasets';
import { fetchMapsFeedPins, withMapsView } from '../lib/maps-feed';
import type { MapsFeedView } from '../lib/maps-view';
import { MapsFeedCanvas } from './maps-feed-canvas';

export async function fetchFeed(signal: AbortSignal, view?: MapsFeedView) {
  return fetchMapsFeedPins(withMapsView(MAPS_PUBLIC_FEEDS.ais, view), signal);
}

export function MapsAis() {
  const t = useTranslations('maps.feeds.ais');
  return (
    <MapsFeedCanvas
      title={t('title')}
      loadingLabel={t('loading')}
      readyMeta={(n) => t('ready', { count: n })}
      emptyTitle={t('emptyTitle')}
      emptyBody={t('emptyBody')}
      sourceHref="https://aisstream.io/"
      sourceLabel="AISStream"
      fetchPins={fetchFeed}
      refreshMs={10000}
      viewportBound
    />
  );
}
