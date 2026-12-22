'use client';

import { useTranslations } from 'next-intl';

import { MAPS_PUBLIC_FEEDS } from '../lib/datasets';
import { fetchMapsFeedPins } from '../lib/maps-feed';
import { gulfStrikesFeedLegend } from '../lib/maps-layer-feed-legends';
import { MapsFeedCanvas } from './maps-feed-canvas';

export async function fetchPins(signal: AbortSignal) {
  const { pins } = await fetchMapsFeedPins(
    MAPS_PUBLIC_FEEDS.gulfStrikes,
    signal,
  );
  return pins;
}

export function MapsGulfStrikes() {
  const t = useTranslations('maps.feeds.gulfStrikes');
  return (
    <MapsFeedCanvas
      title={t('title')}
      loadingLabel={t('loading')}
      readyMeta={(n) => t('ready', { count: n })}
      emptyTitle={t('emptyTitle')}
      emptyBody={t('emptyBody')}
      sourceHref="https://www.bbc.com/news/world/middle_east"
      sourceLabel="BBC Middle East"
      fetchPins={fetchPins}
      refreshMs={120000}
      fitMaxZoom={6}
      legendLayerId="gulf-strikes"
      legend={gulfStrikesFeedLegend()}
    />
  );
}
