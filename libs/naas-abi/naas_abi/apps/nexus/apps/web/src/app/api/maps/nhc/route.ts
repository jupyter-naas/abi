import { mapsPinResponse, mapsUpstreamGet, mapsText } from '../_lib';
import { mapsRoute } from '../_guard';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/**
 * NOAA NHC current tropical storms (CORS-safe proxy).
 * Upstream: https://www.nhc.noaa.gov/CurrentStorms.json
 */
async function handle() {
  try {
    const res = await mapsUpstreamGet(
      'https://www.nhc.noaa.gov/CurrentStorms.json',
      { timeoutMs: 15000 },
    );
    if (!res.ok) {
      return mapsPinResponse([], { error: `NHC ${res.status}` }, { status: 502 });
    }
    const data = (await res.json()) as {
      activeStorms?: Array<{
        id?: string;
        binNumber?: string;
        name?: string;
        classification?: string;
        intensity?: string;
        pressure?: string;
        latitude?: string | number;
        longitude?: string | number;
        latitudeNumeric?: number;
        longitudeNumeric?: number;
      }>;
    };

    const pins = [];
    for (const s of data.activeStorms ?? []) {
      const lat =
        typeof s.latitudeNumeric === 'number'
          ? s.latitudeNumeric
          : parseCoord(s.latitude);
      const lng =
        typeof s.longitudeNumeric === 'number'
          ? s.longitudeNumeric
          : parseCoord(s.longitude);
      if (lat == null || lng == null) continue;
      pins.push({
        id: String(s.id ?? s.binNumber ?? s.name ?? `${lat},${lng}`),
        lat,
        lng,
        label: s.name ?? 'Tropical cyclone',
        detail: [s.classification, s.intensity, s.pressure]
          .filter(Boolean)
          .join(' · '),
        color: '#7c3aed',
        size: 14,
      });
    }

    return mapsPinResponse(pins, { source: 'nhc' }, { cacheSeconds: 300 });
  } catch (err) {
    const t = await mapsText();
    return mapsPinResponse(
      [],
      { error: err instanceof Error ? err.message : t('api.errors.nhcFailed') },
      { status: 502 },
    );
  }
}

function parseCoord(value: string | number | undefined): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  const match = /^(-?\d+(?:\.\d+)?)\s*([NSEW])?$/i.exec(trimmed);
  if (!match) {
    const n = Number(trimmed);
    return Number.isFinite(n) ? n : null;
  }
  let n = Number(match[1]);
  const hemi = (match[2] || '').toUpperCase();
  if (hemi === 'S' || hemi === 'W') n = -Math.abs(n);
  if (hemi === 'N' || hemi === 'E') n = Math.abs(n);
  return Number.isFinite(n) ? n : null;
}

export const GET = mapsRoute('nhc', handle, { perMinute: 120 });
