import { describe, expect, it } from 'vitest';
import { platformBrand, workspaceOrPlatformColors } from './platform-colors';

const TENANT = { primary_color: '#ff5500', accent_color: '#112233' };

describe('platformBrand', () => {
  it("is the platform's colors once the tenant is read", () => {
    expect(platformBrand(TENANT, true)).toEqual({ primary: '#ff5500', accent: '#112233' });
  });

  it('is nothing before: the stylesheet defaults stay, never the built-in fallback', () => {
    expect(platformBrand(TENANT, false)).toBeNull();
  });

  it('is nothing without a primary color', () => {
    expect(platformBrand({ primary_color: '  ', accent_color: '#112233' }, true)).toBeNull();
    expect(platformBrand({ primary_color: null, accent_color: null }, true)).toBeNull();
  });
});

describe('workspaceOrPlatformColors', () => {
  it("inside a workspace, the workspace's colors win", () => {
    expect(workspaceOrPlatformColors({ primaryColor: '#3b82f6', accentColor: '#a855f7' }, TENANT)).toEqual({
      primary: '#3b82f6',
      accent: '#a855f7',
    });
  });

  it("falls back to the platform's colors, then to the built-in ones", () => {
    expect(workspaceOrPlatformColors({ primaryColor: '#3b82f6' }, TENANT)).toEqual({
      primary: '#3b82f6',
      accent: '#3b82f6',
    });
    expect(workspaceOrPlatformColors(undefined, TENANT)).toEqual({ primary: '#ff5500', accent: '#112233' });
    expect(workspaceOrPlatformColors(undefined, { primary_color: '', accent_color: '' })).toEqual({
      primary: '#34D399',
      accent: '#1FA574',
    });
  });
});
