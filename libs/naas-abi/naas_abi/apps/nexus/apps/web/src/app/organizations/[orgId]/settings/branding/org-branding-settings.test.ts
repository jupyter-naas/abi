// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
const authFetch = vi.hoisted(() => vi.fn());
vi.mock('@/stores/auth', async (original) => ({ ...(await original<object>()), authFetch }));

import { useOrganizationStore, type Organization } from '@/stores/organization';
import { createElement } from 'react';
import { OrgBrandingSettings, type OrgBrandingSettingsHandle } from './org-branding-settings';

const ACME = { id: 'acme', name: 'Acme', slug: 'acme', ownerId: 'olivia', logoEmoji: '🦊' } as Organization;

let mounted: Mounted | null = null;

beforeEach(() => {
  authFetch.mockReset();
  // A fresh response per call: the derived theme is read too.
  authFetch.mockImplementation(async () => Response.json({ logo_rectangle_url: '/uploads/acme-wide.png' }));
  useOrganizationStore.setState({ organizations: [ACME], fetchOrganizations: vi.fn(async () => undefined) } as never);
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

async function open() {
  mounted = await mount(OrgBrandingSettings, { orgId: 'acme', orgDisplayName: 'Acme' });
  await mounted.flush();
  return mounted;
}

describe('Organization › Branding', () => {
  it('titles its sections as the other settings pages, the two logos apart', async () => {
    const m = await open();
    expect([...m.host.querySelectorAll('section h3')].map((h) => h.textContent)).toEqual([
      'Square logo',
      'Wide logo',
      'Brand colors',
      'Presentations',
      'Login page background',
      'Login card and inputs',
      'Default workspace theme',
      'Login page footer',
    ]);
    expect(m.host.querySelector('.uppercase')).toBeNull();
    // Without logos: the square block shows the emoji, the wide one says what stands in.
    expect(m.host.querySelector('[data-logo-preview="square"] [data-logo-fallback]')?.textContent).toBe('🦊');
    expect(m.host.querySelector('[data-logo-preview="rectangle"]')?.textContent).toContain('No wide logo');
  });

  it('uploads each logo from its own block', async () => {
    const m = await open();
    const input = m.host.querySelectorAll<HTMLInputElement>('input[type="file"]')[1];
    const file = new File(['png'], 'wide.png', { type: 'image/png' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    const { act } = await import('react');
    await act(async () => input.dispatchEvent(new Event('change', { bubbles: true })));
    await m.flush();
    expect(authFetch).toHaveBeenCalledWith('/api/organizations/acme/upload-logo-rectangle', expect.objectContaining({ method: 'POST' }));
    expect(m.host.querySelector<HTMLImageElement>('[data-logo-preview="rectangle"] img')?.getAttribute('src')).toBe(
      'https://api.example.test/uploads/acme-wide.png'
    );
  });

  it('shows the deck theme derived from the brand, and clears what is reset', async () => {
    authFetch.mockImplementation(async (url: string) =>
      url.endsWith('/slides-theme')
        ? Response.json({
            version: 1,
            id: 'acme',
            name: 'Acme',
            palette: {
              ink: '#1d1d1f',
              background: '#ffffff',
              accents: ['#22c55e', '#0072ce', '#5e5ce6', '#ff375f', '#ff9f0a', '#30b0c7'],
              hyperlink: '#178841',
              followed_hyperlink: '#0072ce',
            },
            fonts: { heading: 'Arial', body: 'Arial' },
            logos: { light: null, dark: null },
          })
        : Response.json({})
    );
    const updateOrganization = vi.fn(async () => ({ ...ACME, paletteAccents: null }) as Organization);
    useOrganizationStore.setState({
      organizations: [{ ...ACME, paletteAccents: ['#171c8f'], headingFont: 'Georgia' }],
      updateOrganization,
    } as never);
    const handle: { current: OrgBrandingSettingsHandle | null } = { current: null };
    const WithHandle = (props: { orgId: string; orgDisplayName: string }) =>
      createElement(OrgBrandingSettings, { ...props, ref: (h: OrgBrandingSettingsHandle | null) => { handle.current = h; } });
    mounted = await mount(WithHandle, { orgId: 'acme', orgDisplayName: 'Acme' });
    await mounted.flush();
    const m = mounted;
    const swatches = [...m.host.querySelectorAll('[data-swatch]')];
    expect(swatches.map((s) => s.getAttribute('data-swatch'))).toEqual([
      'Ink',
      'Background',
      'Accent 1',
      'Accent 2',
      'Accent 3',
      'Accent 4',
      'Accent 5',
      'Accent 6',
    ]);
    // Set: the chosen colour and Reset; derived: the theme's colour and Auto.
    expect(swatches[2].hasAttribute('data-derived')).toBe(false);
    expect(swatches[2].querySelector('input')?.value).toBe('#171c8f');
    expect(swatches[3].hasAttribute('data-derived')).toBe(true);
    expect(swatches[3].querySelector('input')?.value).toBe('#0072ce');
    expect(m.host.querySelector<HTMLSelectElement>('#org-deck-heading-font')?.value).toBe('Georgia');
    expect(m.host.querySelector('#org-deck-body-font option')?.textContent).toBe('Automatic (Arial)');

    const reset = swatches[2].querySelector('button');
    expect(reset?.textContent).toBe('Reset');
    await m.click(reset);
    expect(m.host.querySelectorAll('[data-swatch][data-derived]').length).toBe(8);
    expect(handle.current?.isDirty()).toBe(true);
    const { act } = await import('react');
    await act(async () => {
      await handle.current?.save();
    });
    // A reset field is sent as null: the API derives it again.
    expect(updateOrganization).toHaveBeenCalledWith(
      'acme',
      expect.objectContaining({ paletteAccents: null, paletteInk: null, headingFont: 'Georgia', bodyFont: null })
    );
  });
});
