/** Human-readable map camera lines for the canvas toolbar, in the page's language. */

import { ltrText } from '@/i18n/bidi';
import { msg, type Message } from '@/i18n/message';

/** Shows a message of the catalog (`useText()` in a component). */
export type ToolbarText = (message: Message) => string;

export function formatMapsToolbarCoord(value: number, axis: 'lat' | 'lng', text: ToolbarText): string {
  const hemisphere = axis === 'lat' ? (value >= 0 ? 'N' : 'S') : value >= 0 ? 'E' : 'W';
  return text(msg('maps.toolbar.coord', { value: Math.abs(value), hemisphere }));
}

/** The centre's latitude and longitude, in that order in both directions (#2241). */
export function formatMapsToolbarCenter(lat: number, lng: number, text: ToolbarText): string {
  return ltrText(
    text(
      msg('maps.toolbar.center', {
        lat: formatMapsToolbarCoord(lat, 'lat', text),
        lng: formatMapsToolbarCoord(lng, 'lng', text),
      }),
    ),
  );
}

export function formatMapsToolbarZoom(zoom: number, text: ToolbarText): string {
  return text(msg('maps.toolbar.zoom', { zoom: Math.round(zoom) }));
}

export function formatMapsToolbarViewLine(
  parts: {
    zoom: number;
    lat: number;
    lng: number;
    basemapLabel: string;
    radiusNm?: number;
  },
  text: ToolbarText,
): string {
  const segments = [
    formatMapsToolbarZoom(parts.zoom, text),
    formatMapsToolbarCenter(parts.lat, parts.lng, text),
    parts.basemapLabel,
  ];
  if (parts.radiusNm != null && Number.isFinite(parts.radiusNm)) {
    segments.push(text(msg('maps.toolbar.radius', { radius: Math.round(parts.radiusNm) })));
  }
  return segments.join(' · ');
}
