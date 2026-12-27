import { mapsPinResponse, mapsText } from '../_lib';
import {
  collectFlightPins,
  parseFlightsQuery,
  sampleAircraft,
  viewportAircraft,
} from './flights';
import { mapsRoute } from '../_guard';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/** Maps-owned flights proxy: viewport adsb.lol, global airplanes.live sample. */
async function handle(req: Request) {
  try {
    const url = new URL(req.url);
    const query = parseFlightsQuery(url.searchParams);
    const fetched =
      query.mode === 'viewport'
        ? await viewportAircraft(query.lat, query.lng, query.radiusNm)
        : await sampleAircraft();
    const t = await mapsText();
    const pins = collectFlightPins(fetched.aircraft, fetched.source);
    const observedAt = new Date().toISOString();
    const attribution =
      fetched.source === 'adsb.lol'
        ? 'adsb.lol (ODbL)'
        : 'airplanes.live';
    const coverage =
      query.mode === 'viewport'
        ? t('api.flights.coverageViewport', { radius: query.radiusNm })
        : t('api.flights.coverageSample');
    return mapsPinResponse(pins, {
      empty: pins.length === 0,
      source: fetched.source,
      attribution,
      coverage,
      observedAt,
      stale: false,
      message:
        pins.length === 0
          ? query.mode === 'viewport'
            ? t('api.flights.emptyView')
            : t('api.flights.emptySample')
          : undefined,
    });
  } catch (err) {
    const t = await mapsText();
    return mapsPinResponse(
      [],
      {
        error: err instanceof Error ? err.message : t('api.errors.flightsFailed'),
        empty: true,
        source: 'flights',
      },
      { status: 502 },
    );
  }
}

export const GET = mapsRoute('flights', handle, { perMinute: 240 });
