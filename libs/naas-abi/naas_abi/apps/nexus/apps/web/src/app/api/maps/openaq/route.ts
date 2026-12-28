import { mapsPinResponse, mapsText, mapsUpstreamGet, type MapsText, type MapsTextKey } from '../_lib';
import { mapsRoute } from '../_guard';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/**
 * Air quality samples.
 * Prefers OpenAQ when OPENAQ_API_KEY is set; otherwise Open-Meteo PM2.5 city
 * samples so the Public layer still ships a working canvas.
 */
const OPEN_METEO_CITIES: Array<{ lat: number; lng: number; labelKey: MapsTextKey }> = [
  { lat: 40.71, lng: -74.01, labelKey: 'places.newYork' },
  { lat: 34.05, lng: -118.24, labelKey: 'places.losAngeles' },
  { lat: 51.51, lng: -0.13, labelKey: 'places.london' },
  { lat: 48.86, lng: 2.35, labelKey: 'places.paris' },
  { lat: 52.52, lng: 13.4, labelKey: 'places.berlin' },
  { lat: 35.68, lng: 139.69, labelKey: 'places.tokyo' },
  { lat: 28.61, lng: 77.21, labelKey: 'places.delhi' },
  { lat: 19.43, lng: -99.13, labelKey: 'places.mexicoCity' },
  { lat: -23.55, lng: -46.63, labelKey: 'places.saoPaulo' },
  { lat: 30.04, lng: 31.24, labelKey: 'places.cairo' },
  { lat: 1.35, lng: 103.82, labelKey: 'places.singapore' },
  { lat: -33.87, lng: 151.21, labelKey: 'places.sydney' },
  { lat: 39.9, lng: 116.4, labelKey: 'places.beijing' },
  { lat: 6.52, lng: 3.38, labelKey: 'places.lagos' },
  { lat: 41.01, lng: 28.98, labelKey: 'places.istanbul' },
];

function pmColor(pm25: number): string {
  if (pm25 <= 12) return '#16a34a';
  if (pm25 <= 35) return '#ca8a04';
  if (pm25 <= 55) return '#ea580c';
  return '#dc2626';
}

async function handle() {
  const t = await mapsText();
  const apiKey = process.env.OPENAQ_API_KEY?.trim();

  if (apiKey) {
    try {
      const res = await mapsUpstreamGet(
        'https://api.openaq.org/v3/locations?limit=100&sort=lastUpdated&order_by=desc',
        {
          timeoutMs: 20000,
          headers: { 'X-API-Key': apiKey },
        },
      );
      if (res.ok) {
        const data = (await res.json()) as {
          results?: Array<{
            id?: number | string;
            name?: string;
            locality?: string;
            country?: { name?: string; code?: string };
            coordinates?: { latitude?: number; longitude?: number };
          }>;
        };
        const pins = [];
        for (const loc of data.results ?? []) {
          const lat = loc.coordinates?.latitude;
          const lng = loc.coordinates?.longitude;
          if (lat == null || lng == null) continue;
          if (!Number.isFinite(lat) || !Number.isFinite(lng)) continue;
          pins.push({
            id: String(loc.id ?? `${lat},${lng}`),
            lat,
            lng,
            label: loc.name || loc.locality || t('api.openaq.station'),
            detail: `${loc.country?.name ?? loc.country?.code ?? t('api.openaq.unknownCountry')} · OpenAQ`,
            color: '#059669',
            size: 8,
          });
        }
        if (pins.length > 0) {
          return mapsPinResponse(pins, { source: 'openaq' }, { cacheSeconds: 300 });
        }
      }
    } catch {
      // fall through to Open-Meteo
    }
  }

  const pins = await fetchOpenMeteo(t);
  return mapsPinResponse(
    pins,
    {
      source: 'open-meteo',
      note: apiKey
        ? t('api.openaq.fallbackFailed')
        : t('api.openaq.fallbackNoKey'),
    },
    { cacheSeconds: 300 },
  );
}

async function fetchOpenMeteo(t: MapsText) {
  const pins: Array<{
    id: string;
    lat: number;
    lng: number;
    label: string;
    detail: string;
    color: string;
  }> = [];
  await Promise.all(
    OPEN_METEO_CITIES.map(async (city) => {
      try {
        const url = `https://air-quality-api.open-meteo.com/v1/air-quality?latitude=${city.lat}&longitude=${city.lng}&current=pm2_5`;
        const res = await mapsUpstreamGet(url, { timeoutMs: 10000 });
        if (!res.ok) return;
        const data = (await res.json()) as {
          current?: { pm2_5?: number };
        };
        const pm25 = data.current?.pm2_5;
        if (typeof pm25 !== 'number') return;
        pins.push({
          id: city.labelKey,
          lat: city.lat,
          lng: city.lng,
          label: t(city.labelKey),
          detail: `PM2.5 ${pm25.toFixed(1)} µg/m³ · Open-Meteo`,
          color: pmColor(pm25),
        });
      } catch {
        // skip city
      }
    }),
  );
  return pins;
}

export const GET = mapsRoute('openaq', handle, { perMinute: 30, cacheSeconds: 300 });
