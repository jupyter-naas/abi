// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { attachMapsControls } from './leaflet-map';

/** The classes of the bottom corner that holds the zoom, and what the corner holds from top to bottom. */
async function controls(dir: 'ltr' | 'rtl') {
  const L = await import('leaflet');
  const container = document.createElement('div');
  container.setAttribute('dir', dir);
  document.body.appendChild(container);
  const map = L.map(container, { zoomControl: false }).setView([20, 0], 2);
  attachMapsControls(L, map);
  const corner = container.querySelector('.leaflet-control-zoom')!.parentElement!;
  return {
    corner: corner.className,
    order: [...corner.children].map((child) =>
      child.classList.contains('leaflet-control-zoom') ? 'zoom' : 'attribution',
    ),
    pane: map.getPane('mapPane')!.getAttribute('dir'),
  };
}

describe('attachMapsControls', () => {
  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('puts the zoom above the attribution at the bottom right, left to right', async () => {
    expect(await controls('ltr')).toEqual({
      corner: 'leaflet-bottom leaflet-right',
      order: ['zoom', 'attribution'],
      pane: 'ltr',
    });
  });

  it('puts them at the bottom left in a right-to-left page; the map itself does not mirror', async () => {
    expect(await controls('rtl')).toEqual({
      corner: 'leaflet-bottom leaflet-left',
      order: ['zoom', 'attribution'],
      pane: 'ltr',
    });
  });
});
