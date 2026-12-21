'use client';

import { useTranslations } from 'next-intl';

import { MAPS_PUBLIC_FEEDS } from '../lib/datasets';
import { eonetEventsToPins } from '../lib/maps-feed';
import { MapsFeedCanvas } from './maps-feed-canvas';

export async function fetchPins(signal: AbortSignal) {
  const res = await fetch(MAPS_PUBLIC_FEEDS.volcanoes, { signal });
  if (!res.ok) throw new Error(`EONET volcanoes ${res.status}`);
  return eonetEventsToPins(await res.json(), '#7c3aed');
}

export function MapsVolcanoes() {
  const t = useTranslations('maps.feeds.volcanoes');
  return (
    <MapsFeedCanvas
      title={t('title')}
      loadingLabel={t('loading')}
      readyMeta={(n) => t('ready', { count: n })}
      emptyTitle={t('emptyTitle')}
      emptyBody={t('emptyBody')}
      sourceHref="https://eonet.gsfc.nasa.gov/"
      sourceLabel="EONET"
      fetchPins={fetchPins}
    />
  );
}
