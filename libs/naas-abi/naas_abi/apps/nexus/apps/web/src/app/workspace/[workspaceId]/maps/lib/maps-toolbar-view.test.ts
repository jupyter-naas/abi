import { ltrText } from '@/i18n/bidi';
import { testText } from '@/i18n/testing';
import { describe, expect, it } from 'vitest';

import {
  formatMapsToolbarCenter,
  formatMapsToolbarViewLine,
  formatMapsToolbarZoom,
} from './maps-toolbar-view';

const translator = (locale: 'en' | 'fr') => testText(locale);
const en = translator('en');

describe('maps-toolbar-view', () => {
  it('formats zoom and center for the toolbar', () => {
    expect(formatMapsToolbarZoom(5.4, en)).toBe('Zoom 5');
    expect(formatMapsToolbarCenter(48.8566, 2.3522, en)).toBe(ltrText('48.86°N, 2.35°E'));
    expect(formatMapsToolbarCenter(48.8566, -2.3522, translator('fr'))).toBe(ltrText('48,86°N, 2,35°O'));
  });

  it('joins view segments with basemap and optional radius', () => {
    expect(
      formatMapsToolbarViewLine(
        {
          zoom: 8,
          lat: -33.87,
          lng: 151.21,
          basemapLabel: 'Street',
          radiusNm: 42.7,
        },
        en,
      ),
    ).toBe(`Zoom 8 · ${ltrText('33.87°S, 151.21°E')} · Street · ~43 nm view`);
  });
});
