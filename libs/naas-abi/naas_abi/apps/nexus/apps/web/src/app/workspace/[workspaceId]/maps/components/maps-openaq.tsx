'use client';

import { useTranslations } from 'next-intl';

import { MAPS_PUBLIC_FEEDS } from '../lib/datasets';
import { fetchMapsFeedPins } from '../lib/maps-feed';
import { MapsFeedCanvas } from './maps-feed-canvas';

let lastReason: string | null = null;

export async function fetchPins(signal: AbortSignal) {
  const { pins, reason } = await fetchMapsFeedPins(
    MAPS_PUBLIC_FEEDS.openaq,
    signal,
  );
  if (reason) lastReason = reason;
  return pins;
}

export function MapsOpenaq() {
  const t = useTranslations('maps.feeds.openaq');
  return (
    <MapsFeedCanvas
      title={t('title')}
      loadingLabel={t('loading')}
      readyMeta={(n) => t('ready', { count: n })}
      emptyTitle={t('emptyTitle')}
      emptyBody={lastReason ?? t('emptyBody')}
      sourceHref="https://openaq.org/"
      sourceLabel="openaq.org"
      fetchPins={fetchPins}
    />
  );
}
