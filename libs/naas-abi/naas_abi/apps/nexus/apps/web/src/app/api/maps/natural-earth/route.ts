import { NextResponse } from 'next/server';

import { mapsUpstreamGet, mapsText } from '../_lib';
import { mapsRoute } from '../_guard';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const NATURAL_EARTH_COUNTRIES =
  'https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson';

/** Natural Earth 110m countries, proxied so the browser does not call GitHub. */
async function handle() {
  try {
    const res = await mapsUpstreamGet(NATURAL_EARTH_COUNTRIES, { timeoutMs: 20000 });
    if (!res.ok) {
      return NextResponse.json({ error: `Natural Earth ${res.status}` }, { status: 502 });
    }
    return new NextResponse(await res.text(), {
      status: 200,
      headers: {
        'Content-Type': 'application/geo+json',
        'Cache-Control': 'public, max-age=86400',
      },
    });
  } catch (err) {
    const t = await mapsText();
    const message = err instanceof Error ? err.message : t('api.errors.naturalEarthUnavailable');
    return NextResponse.json({ error: message }, { status: 502 });
  }
}

export const GET = mapsRoute('natural-earth', handle, { perMinute: 120 });
