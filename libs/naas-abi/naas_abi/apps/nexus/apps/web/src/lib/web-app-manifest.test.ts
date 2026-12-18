import { describe, expect, it } from 'vitest';
import { buildManifest, LIGHT_BACKGROUND } from './web-app-manifest';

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
    expect(buildManifest(null).icons?.map((icon) => icon.src)).toEqual(['/favicon.ico', '/abi-logo-rounded.png']);
  });
});
