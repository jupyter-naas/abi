'use client';

import { useTranslations } from 'next-intl';
import { msg, translate, useText } from '@/i18n/message';
import { MAPS_PUBLIC_FEEDS, mapsDatasetTitle } from '../lib/datasets';
import type { MapsPinMarker } from '../lib/leaflet-map';
import { temperatureFeedLegend } from '../lib/maps-layer-feed-legends';
import { MapsFeedCanvas } from './maps-feed-canvas';

interface TempPin {
  lat: number;
  lng: number;
  tempC: number;
  place: TempPlace;
}

/** Coarse global sample points (land-biased). Open-Meteo, no API key. City names: `maps.places`. */
const TEMP_SAMPLE_POINTS = [
  { lat: 64.15, lng: -21.94, place: 'reykjavik' },
  { lat: 59.91, lng: 10.75, place: 'oslo' },
  { lat: 59.33, lng: 18.07, place: 'stockholm' },
  { lat: 55.76, lng: 37.62, place: 'moscow' },
  { lat: 52.52, lng: 13.4, place: 'berlin' },
  { lat: 51.51, lng: -0.13, place: 'london' },
  { lat: 48.86, lng: 2.35, place: 'paris' },
  { lat: 41.9, lng: 12.5, place: 'rome' },
  { lat: 40.42, lng: -3.7, place: 'madrid' },
  { lat: 37.98, lng: 23.73, place: 'athens' },
  { lat: 30.04, lng: 31.24, place: 'cairo' },
  { lat: 33.57, lng: -7.59, place: 'casablanca' },
  { lat: 6.52, lng: 3.38, place: 'lagos' },
  { lat: -1.29, lng: 36.82, place: 'nairobi' },
  { lat: -26.2, lng: 28.04, place: 'johannesburg' },
  { lat: 24.71, lng: 46.68, place: 'riyadh' },
  { lat: 25.2, lng: 55.27, place: 'dubai' },
  { lat: 28.61, lng: 77.21, place: 'delhi' },
  { lat: 19.08, lng: 72.88, place: 'mumbai' },
  { lat: 13.76, lng: 100.5, place: 'bangkok' },
  { lat: 1.35, lng: 103.82, place: 'singapore' },
  { lat: -6.21, lng: 106.85, place: 'jakarta' },
  { lat: 35.68, lng: 139.69, place: 'tokyo' },
  { lat: 37.57, lng: 126.98, place: 'seoul' },
  { lat: 39.9, lng: 116.4, place: 'beijing' },
  { lat: 31.23, lng: 121.47, place: 'shanghai' },
  { lat: -33.87, lng: 151.21, place: 'sydney' },
  { lat: -37.81, lng: 144.96, place: 'melbourne' },
  { lat: -41.29, lng: 174.78, place: 'wellington' },
  { lat: 21.31, lng: -157.86, place: 'honolulu' },
  { lat: 61.22, lng: -149.9, place: 'anchorage' },
  { lat: 49.28, lng: -123.12, place: 'vancouver' },
  { lat: 47.61, lng: -122.33, place: 'seattle' },
  { lat: 37.77, lng: -122.42, place: 'sanFrancisco' },
  { lat: 34.05, lng: -118.24, place: 'losAngeles' },
  { lat: 36.17, lng: -115.14, place: 'lasVegas' },
  { lat: 39.74, lng: -104.99, place: 'denver' },
  { lat: 41.88, lng: -87.63, place: 'chicago' },
  { lat: 29.76, lng: -95.37, place: 'houston' },
  { lat: 25.76, lng: -80.19, place: 'miami' },
  { lat: 40.71, lng: -74.01, place: 'newYork' },
  { lat: 45.5, lng: -73.57, place: 'montreal' },
  { lat: 19.43, lng: -99.13, place: 'mexicoCity' },
  { lat: 9.93, lng: -84.09, place: 'sanJoseCr' },
  { lat: 4.71, lng: -74.07, place: 'bogota' },
  { lat: -12.05, lng: -77.04, place: 'lima' },
  { lat: -23.55, lng: -46.63, place: 'saoPaulo' },
  { lat: -34.6, lng: -58.38, place: 'buenosAires' },
  { lat: -33.45, lng: -70.67, place: 'santiago' },
  { lat: 55.75, lng: -3.19, place: 'edinburgh' },
  { lat: 53.35, lng: -6.26, place: 'dublin' },
  { lat: 50.45, lng: 30.52, place: 'kyiv' },
  { lat: 41.01, lng: 28.98, place: 'istanbul' },
  { lat: 35.69, lng: 51.39, place: 'tehran' },
  { lat: 33.69, lng: 73.04, place: 'islamabad' },
  { lat: 23.81, lng: 90.41, place: 'dhaka' },
  { lat: 14.6, lng: 120.98, place: 'manila' },
  { lat: -8.65, lng: 115.22, place: 'denpasar' },
  { lat: -15.78, lng: -47.93, place: 'brasilia' },
  { lat: 64.84, lng: -147.72, place: 'fairbanks' },
] as const satisfies ReadonlyArray<{ lat: number; lng: number; place: string }>;

type TempPlace = (typeof TEMP_SAMPLE_POINTS)[number]['place'];

function tempColor(tempC: number): string {
  if (tempC <= -10) return '#1e3a8a';
  if (tempC <= 0) return '#2563eb';
  if (tempC <= 10) return '#38bdf8';
  if (tempC <= 18) return '#4ade80';
  if (tempC <= 26) return '#facc15';
  if (tempC <= 32) return '#f97316';
  return '#dc2626';
}

function chunk<T>(items: readonly T[], size: number): T[][] {
  const out: T[][] = [];
  for (let i = 0; i < items.length; i += size) {
    out.push(items.slice(i, i + size));
  }
  return out;
}

async function loadTemperatureSamples(signal: AbortSignal): Promise<TempPin[]> {
  const pins: TempPin[] = [];
  for (const batch of chunk(TEMP_SAMPLE_POINTS, 40)) {
    const url = new URL(MAPS_PUBLIC_FEEDS.temperature);
    url.searchParams.set('latitude', batch.map((p) => p.lat).join(','));
    url.searchParams.set('longitude', batch.map((p) => p.lng).join(','));
    url.searchParams.set('current', 'temperature_2m');
    const res = await fetch(url.toString(), { signal });
    if (!res.ok) throw new Error(`Open-Meteo ${res.status}`);
    const raw = await res.json();
    const rows = Array.isArray(raw) ? raw : [raw];
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i] as {
        latitude?: number;
        longitude?: number;
        current?: { temperature_2m?: number };
      };
      const tempC = row.current?.temperature_2m;
      if (typeof tempC !== 'number' || !Number.isFinite(tempC)) continue;
      const meta = batch[i];
      pins.push({
        lat: row.latitude ?? meta.lat,
        lng: row.longitude ?? meta.lng,
        tempC,
        place: meta.place,
      });
    }
  }
  return pins;
}

/** City temperature samples as pins for the combined map, labelled in the page's language. */
export async function fetchPins(signal: AbortSignal): Promise<MapsPinMarker[]> {
  const samples = await loadTemperatureSamples(signal);
  const detail = translate(msg('maps.temperature.pinDetail'));
  return samples.map((pin) => ({
    id: pin.place,
    lat: pin.lat,
    lng: pin.lng,
    label: translate(
      msg('maps.temperature.pinLabel', { place: translate(msg(`maps.places.${pin.place}`)), temp: pin.tempC }),
    ),
    detail,
    color: tempColor(pin.tempC),
  }));
}

/**
 * Current 2m air temperature samples via Open-Meteo (free, no API key).
 */
export function MapsTemperature() {
  const t = useTranslations('maps.temperature');
  const text = useText();
  return (
    <MapsFeedCanvas
      title={text(mapsDatasetTitle('temperature'))}
      loadingLabel={t('loading')}
      readyMeta={(count) => t('readyMeta', { count })}
      sourceHref="https://open-meteo.com/"
      sourceLabel="Open-Meteo"
      fetchPins={fetchPins}
      fitMaxZoom={4}
      legendLayerId="temperature"
      legend={temperatureFeedLegend()}
    />
  );
}
