'use client';

import { useTranslations } from 'next-intl';

import { MAPS_PUBLIC_FEEDS } from '../lib/datasets';
import { fetchMapsFeedPins } from '../lib/maps-feed';
import { MapsFeedCanvas } from './maps-feed-canvas';

export async function fetchPins(signal: AbortSignal) {
  const { pins } = await fetchMapsFeedPins(MAPS_PUBLIC_FEEDS.iss, signal);
  return pins;
}

export function MapsIss() {
  const t = useTranslations('maps.feeds.iss');
  return (
    <MapsFeedCanvas
      title={t('title')}
      loadingLabel={t('loading')}
      readyMeta={() => t('ready')}
      emptyTitle={t('emptyTitle')}
      emptyBody={t('emptyBody')}
      sourceHref="http://open-notify.org/Open-Notify-API/ISS-Location-Now/"
      sourceLabel="open-notify"
      fetchPins={fetchPins}
      refreshMs={15000}
      fitMaxZoom={3}
    />
  );
}
