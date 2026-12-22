import { describe, expect, it } from 'vitest';
import { testTranslator } from '@/i18n/testing';
import { configuredColors, platformColorChoices, platformColors, platformColorsRequest } from './colors-model';
import { siteIdentitySections, siteName, type SiteIdentity, type SiteRow } from './general-model';

const SITE: SiteIdentity = {
  name: 'Acme Portal',
  domain: 'acme.example',
  ontology_namespace: 'https://ontology.acme.example/',
  tab_title: 'Acme | Nexus',
  favicon_url: 'https://acme.example/favicon.ico',
  logo_url: '/logos/acme.png',
  logo_rectangle_url: null,
  logo_emoji: '',
  primary_color: '#003366',
  accent_color: '#0055AA',
  configured_primary_color: '#003366',
  configured_accent_color: '#0055AA',
  colors_customized: false,
  background_color: '#FFFFFF',
  login_card_max_width: '440px',
  login_card_padding: '2.5rem 3rem 3rem',
  login_card_color: '#FFFFFF',
  login_text_color: null,
  login_input_color: '#F4F4F4',
  login_border_radius: '0',
  show_terms_footer: false,
  show_powered_by: true,
};

const ADDRESSES = { webAddress: 'https://nexus.acme.example', apiAddress: 'https://api.acme.example' };

// A row as the page shows it under the English catalog: its name, its key and its value.
const t = testTranslator('en');
const labelled = (r: SiteRow) => ({ key: r.key, label: t(`settings.platform.general.rows.${r.id}`), value: r.value });

function row(sectionId: string, label: string) {
  const section = siteIdentitySections(SITE, ADDRESSES).find((s) => s.id === sectionId);
  return section?.rows.map(labelled).find((r) => r.label === label);
}

describe('siteName', () => {
  it('is the configured name, else the tab title', () => {
    expect(siteName(SITE)).toBe('Acme Portal');
    expect(siteName({ name: '  ', tab_title: 'Acme | Nexus' })).toBe('Acme | Nexus');
  });
});

describe('siteIdentitySections', () => {
  it('reads identity, default logo, sign-in page and addresses, in that order', () => {
    expect(siteIdentitySections(SITE, ADDRESSES).map((s) => s.id)).toEqual([
      'identity',
      'logo',
      'sign-in',
      'addresses',
    ]);
  });

  it('names each value by its key under tenant:', () => {
    expect(row('identity', 'Favicon')).toEqual({
      key: 'favicon_url',
      label: 'Favicon',
      value: { kind: 'image', url: 'https://acme.example/favicon.ico' },
    });
    expect(row('sign-in', 'Background color')?.value).toEqual({ kind: 'color', color: '#FFFFFF' });
  });

  it('shows what is not configured as not set', () => {
    expect(row('logo', 'Wide logo')?.value).toEqual({ kind: 'unset' });
    expect(row('logo', 'Emoji')?.value).toEqual({ kind: 'unset' });
    expect(row('sign-in', 'Text color')?.value).toEqual({ kind: 'unset' });
  });

  it('gives a bare radius its unit and shows the footer switches', () => {
    expect(row('sign-in', 'Corner radius')?.value).toEqual({ kind: 'text', text: '0px' });
    expect(row('sign-in', '"Powered by" line')?.value).toEqual({ kind: 'flag', on: true });
  });

  it('lists the addresses the deployment decides, with no configuration key', () => {
    const addresses = siteIdentitySections(SITE, ADDRESSES).find((s) => s.id === 'addresses');
    expect(addresses?.rows.map(labelled)).toEqual([
      { key: null, label: 'Web address', value: { kind: 'url', url: 'https://nexus.acme.example' } },
      { key: null, label: 'API address', value: { kind: 'url', url: 'https://api.acme.example' } },
      { key: null, label: 'Ontology namespace', value: { kind: 'text', text: 'https://ontology.acme.example/' } },
    ]);
  });

  it('shows the domain in the site identity, under the name', () => {
    const identity = siteIdentitySections(SITE, ADDRESSES).find((s) => s.id === 'identity');
    expect(identity?.rows.slice(0, 2).map((r) => labelled(r).label)).toEqual(['Name', 'Domain']);
    expect(row('identity', 'Domain')).toEqual({
      key: 'domain',
      label: 'Domain',
      value: { kind: 'text', text: 'acme.example' },
    });
  });

  it('shows no domain and no namespace as not set', () => {
    const sections = siteIdentitySections({ ...SITE, domain: null, ontology_namespace: undefined }, ADDRESSES);
    const find = (id: string, label: string) =>
      sections.find((s) => s.id === id)?.rows.map(labelled).find((r) => r.label === label)?.value;
    expect(find('identity', 'Domain')).toEqual({ kind: 'unset' });
    expect(find('addresses', 'Ontology namespace')).toEqual({ kind: 'unset' });
  });
});

describe('the platform colors', () => {
  const CUSTOM: SiteIdentity = {
    ...SITE,
    primary_color: '#ff5500',
    accent_color: '#112233',
    colors_customized: true,
  };

  it('are edited in Colors, not listed again among the sign-in rows', () => {
    expect(row('sign-in', 'Primary color')).toBeUndefined();
    expect(row('sign-in', 'Accent color')).toBeUndefined();
  });

  it('start from the effective colors, and whether the platform set its own', () => {
    expect(platformColors(SITE)).toEqual({ primary_color: '#003366', accent_color: '#0055AA', customized: false });
    expect(platformColors(CUSTOM)).toEqual({ primary_color: '#ff5500', accent_color: '#112233', customized: true });
  });

  it("reset to the configuration's colors", () => {
    expect(configuredColors(CUSTOM)).toEqual({ primary_color: '#003366', accent_color: '#0055AA', customized: false });
    // An API without the configured colors: the effective ones stand in.
    expect(configuredColors({ ...CUSTOM, configured_primary_color: null, configured_accent_color: undefined })).toEqual({
      primary_color: '#ff5500',
      accent_color: '#112233',
      customized: false,
    });
  });

  it("offer the configuration's colors first, then the presets they are not among", () => {
    const choices = platformColorChoices({ ...CUSTOM, configured_primary_color: '#22C55E' });
    expect(choices.slice(0, 2)).toEqual([
      { name: 'Configured primary', value: '#22C55E' },
      { name: 'Configured accent', value: '#0055AA' },
    ]);
    expect(choices.filter((c) => c.value.toLowerCase() === '#22c55e')).toHaveLength(1);
    expect(choices.map((c) => c.name)).toContain('Blue');
  });

  it('save as a PUT of both colors, or a DELETE back to the configuration', () => {
    expect(platformColorsRequest({ primary_color: '#ff5500', accent_color: '#112233', customized: true })).toEqual({
      method: 'PUT',
      body: { primary_color: '#ff5500', accent_color: '#112233' },
    });
    expect(platformColorsRequest({ primary_color: '#003366', accent_color: '#0055AA', customized: false })).toEqual({
      method: 'DELETE',
    });
  });
});
