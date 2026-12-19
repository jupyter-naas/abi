import { describe, expect, it } from 'vitest';
import {
  appleTouchIcon,
  buildManifest,
  DARK_BACKGROUND,
  LIGHT_BACKGROUND,
  themeColorFor,
  viewportThemeColor,
} from './web-app-manifest';

describe('the web app manifest', () => {
  it('opens full screen, like an installed app', () => {
    expect(buildManifest(null).display).toBe('standalone');
    expect(buildManifest(null).start_url).toBe('/');
  });

  it("takes the tenant's name, else its tab title, else Nexus", () => {
    expect(buildManifest({ name: 'Acme', tab_title: 'ABI' }).name).toBe('Acme');
    expect(buildManifest({ name: null, tab_title: 'ABI' }).name).toBe('ABI');
    expect(buildManifest({ name: '  ', tab_title: '' }).name).toBe('Nexus');
    expect(buildManifest(null).short_name).toBe('Nexus');
  });

  it("paints the splash and the title bar in the tenant's background, else the app's", () => {
    expect(buildManifest({ background_color: '#FFFFFF' }).theme_color).toBe('#FFFFFF');
    expect(buildManifest(null).background_color).toBe(LIGHT_BACKGROUND);
  });

  it('lists the icons shipped in public/', () => {
    expect(buildManifest(null).icons?.map((icon) => icon.src)).toEqual([
      '/favicon.ico',
      '/apple-touch-icon.png',
      '/abi-logo-rounded.png',
    ]);
  });

  it("uses a white-label tenant's logo as its icon (#2115)", () => {
    expect(buildManifest({ name: 'Acme', logo_url: 'https://cdn.acme.test/logo.png' }).icons).toEqual([
      { src: 'https://cdn.acme.test/logo.png', sizes: 'any', purpose: 'any' },
    ]);
    expect(buildManifest({ logo_url: '  ' }).icons?.[0].src).toBe('/favicon.ico');
  });
});

describe('the home screen icon', () => {
  it("is the tenant's logo, else ABI's at 180 px, never the favicon", () => {
    expect(appleTouchIcon({ logo_url: '/logos/acme.png' })).toEqual({ url: '/logos/acme.png' });
    expect(appleTouchIcon(null)).toEqual({ url: '/apple-touch-icon.png', sizes: '180x180' });
  });
});

describe('the browser bar colour', () => {
  it("follows the theme the app shows, not the phone's", () => {
    expect(themeColorFor('dark')).toBe(DARK_BACKGROUND);
    expect(themeColorFor('light')).toBe(LIGHT_BACKGROUND);
    expect(themeColorFor(undefined)).toBe(LIGHT_BACKGROUND);
  });

  it("starts from the platform's default theme, or the phone's when it follows the system", () => {
    expect(viewportThemeColor('dark')).toBe(DARK_BACKGROUND);
    expect(viewportThemeColor('light')).toBe(LIGHT_BACKGROUND);
    expect(viewportThemeColor('system')).toEqual([
      { media: '(prefers-color-scheme: light)', color: LIGHT_BACKGROUND },
      { media: '(prefers-color-scheme: dark)', color: DARK_BACKGROUND },
    ]);
  });
});
