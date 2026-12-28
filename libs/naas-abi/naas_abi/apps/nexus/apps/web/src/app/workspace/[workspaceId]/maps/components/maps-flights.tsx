'use client';

import { useTranslations } from 'next-intl';

import { MAPS_PUBLIC_FEEDS } from '../lib/datasets';
import { fetchMapsFeedPins, withMapsView } from '../lib/maps-feed';
import type { MapsFeedView } from '../lib/maps-view';
import { MapsFeedCanvas } from './maps-feed-canvas';

export async function fetchFeed(signal: AbortSignal, view?: MapsFeedView) {
  return fetchMapsFeedPins(withMapsView(MAPS_PUBLIC_FEEDS.flights, view), signal);
}

export function MapsFlights() {
  const t = useTranslations('maps.feeds.flights');
  return (
    <MapsFeedCanvas
      title={t('title')}
      loadingLabel={t('loading')}
      readyMeta={(n) => t('ready', { count: n })}
      emptyTitle={t('emptyTitle')}
      emptyBody={t('emptyBody')}
      sourceHref="https://adsb.lol/"
      sourceLabel="adsb.lol / airplanes.live"
      fetchPins={fetchFeed}
      refreshMs={30000}
      viewportBound
    />
  );
}
