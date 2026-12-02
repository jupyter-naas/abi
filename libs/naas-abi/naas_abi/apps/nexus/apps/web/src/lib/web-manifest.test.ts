import { describe, expect, it } from 'vitest';

import { buildManifest, DEFAULT_ICONS } from './web-manifest';

describe('buildManifest', () => {
  it('names the app after the tenant, else its tab title, else Nexus', () => {
    expect(buildManifest({ name: 'Acme', tab_title: 'Acme Portal' }).name).toBe('Acme');
    expect(buildManifest({ name: null, tab_title: 'Acme Portal' }).name).toBe('Acme Portal');
    expect(buildManifest(null).name).toBe('Nexus');
  });

  it('opens standalone on the whole site, in the tenant colors', () => {
    const manifest = buildManifest({ name: 'Acme', primary_color: '#112233', background_color: '#fafafa' });
    expect(manifest).toMatchObject({
      start_url: '/',
      scope: '/',
      display: 'standalone',
      theme_color: '#112233',
      background_color: '#fafafa',
    });
    expect(buildManifest({ primary_color: 'red; x' }).theme_color).toBe('#34D399');
  });

  it('keeps the default icons and puts a vector tenant logo first', () => {
    expect(buildManifest(null).icons).toEqual(DEFAULT_ICONS);
    const icons = buildManifest({ logo_url: 'https://cdn.example.com/logo.svg?v=2' }).icons;
    expect(icons[0]).toEqual({
      src: 'https://cdn.example.com/logo.svg?v=2',
      sizes: 'any',
      type: 'image/svg+xml',
      purpose: 'any',
    });
    expect(icons.slice(1)).toEqual(DEFAULT_ICONS);
    // A raster logo has no size the manifest can state: the defaults only.
    expect(buildManifest({ logo_url: 'https://cdn.example.com/logo.png' }).icons).toEqual(DEFAULT_ICONS);
    expect(buildManifest({ logo_url: 'javascript:x' }).icons).toEqual(DEFAULT_ICONS);
    expect(buildManifest({ logo_url: '//other.example.com/x.png' }).icons).toEqual(DEFAULT_ICONS);
    expect(DEFAULT_ICONS.some((icon) => icon.purpose === 'maskable')).toBe(true);
  });

  it('keeps the short name short', () => {
    expect(buildManifest({ name: 'Acme' }).short_name).toBe('Acme');
    expect(buildManifest({ name: 'Acme Intelligence Platform' }).short_name).toBe('Acme');
    expect(buildManifest({ name: 'Supercalifragilistic' }).short_name).toHaveLength(12);
  });
});
