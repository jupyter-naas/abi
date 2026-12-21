// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { rememberBrandColors } from '@/lib/brand-color-cache';
import { colorsOfOrganization, knownOrganizationBrand } from './org-settings-brand';

afterEach(() => {
  localStorage.clear();
});

describe('the colours Organization settings paints before its read answers', () => {
  it('reads snake_case and camelCase payloads', () => {
    expect(colorsOfOrganization({ primary_color: '#0057B8', accent_color: '#0B1F3A' })).toEqual({
      primary: '#0057B8',
      accent: '#0B1F3A',
    });
    expect(colorsOfOrganization({ primaryColor: '#112233' })).toEqual({ primary: '#112233', accent: null });
  });

  it('takes the listed organization colour, then the colours this page last kept', () => {
    expect(
      knownOrganizationBrand('org-1', { id: 'org-1', primaryColor: '#0057B8', accentColor: '#0B1F3A' })
    ).toEqual({ primary: '#0057B8', accent: '#0B1F3A' });

    rememberBrandColors('/organizations/org-2/settings/general', { '--color-primary': '#112233' });
    expect(knownOrganizationBrand('org-2', { id: 'org-2', primaryColor: null, accentColor: null })).toEqual({
      primary: '#112233',
      accent: '#112233',
    });
  });

  it('stays unknown rather than falling back to Nexus green', () => {
    expect(knownOrganizationBrand('org-3', { id: 'org-3', primaryColor: null, accentColor: null })).toBeUndefined();
    expect(knownOrganizationBrand('org-3')).toBeUndefined();
  });
});
