import { NextResponse } from 'next/server';

import { mapsUpstreamGet, mapsText } from '../_lib';
import { compactCountryCenters, type CountryCenterRow } from './centers';
import { mapsRoute } from '../_guard';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/** Natural Earth 50m countries: small states included (Singapore, Malta, Bahrain…). */
const NATURAL_EARTH_50M =
  'https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_0_countries.geojson';

let cached: CountryCenterRow[] | null = null;

/**
 * Country label points, names and continents for group-by-country / continent.
 * The 3 MB source is reduced to a few KB once per server process.
 */
async function handle() {
  try {
    if (!cached) {
      const res = await mapsUpstreamGet(NATURAL_EARTH_50M, { timeoutMs: 30000 });
      if (!res.ok) {
        return NextResponse.json({ error: `Natural Earth ${res.status}` }, { status: 502 });
      }
      cached = compactCountryCenters(await res.json());
    }
    return NextResponse.json(
      { countries: cached },
      { headers: { 'Cache-Control': 'public, max-age=86400' } },
    );
  } catch (err) {
    const t = await mapsText();
    const message = err instanceof Error ? err.message : t('api.errors.naturalEarthUnavailable');
    return NextResponse.json({ error: message }, { status: 502 });
  }
}

export const GET = mapsRoute('country-centers', handle, { perMinute: 120 });
