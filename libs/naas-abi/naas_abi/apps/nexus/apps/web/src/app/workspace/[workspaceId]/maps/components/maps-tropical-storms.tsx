'use client';

import { useTranslations } from 'next-intl';

import { MAPS_PUBLIC_FEEDS } from '../lib/datasets';
import { fetchMapsFeedPins } from '../lib/maps-feed';
import { MapsFeedCanvas } from './maps-feed-canvas';

export async function fetchPins(signal: AbortSignal) {
  const { pins } = await fetchMapsFeedPins(
    MAPS_PUBLIC_FEEDS.tropicalStorms,
    signal,
  );
  return pins;
}

export function MapsTropicalStorms() {
  const t = useTranslations('maps.feeds.tropicalStorms');
  return (
    <MapsFeedCanvas
      title={t('title')}
      loadingLabel={t('loading')}
      readyMeta={(n) => t('ready', { count: n })}
      emptyTitle={t('emptyTitle')}
      emptyBody={t('emptyBody')}
      sourceHref="https://www.nhc.noaa.gov/"
      sourceLabel="NHC"
      fetchPins={fetchPins}
      fitMaxZoom={4}
    />
  );
}
