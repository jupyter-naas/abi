// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act } from 'react';

const refresh = vi.fn();
let pathname = '/workspace/w1/home';
vi.mock('next/navigation', () => ({
  useRouter: () => ({ refresh }),
  usePathname: () => pathname,
}));

import { mount, type Mounted } from '@/lib/testing/mount';
import { useAuthStore, type User } from '@/stores/auth';
import { readLanguageChoice, workspaceBasePath, writeLanguageChoice, writeOrganizationLanguage } from './locale-cookies';
import { LocaleSync } from './locale-sync';

const ada: User = { id: 'ada', email: 'ada@example.invalid', name: 'Ada', createdAt: new Date() };
let mounted: Mounted | null = null;

function clearCookies() {
  for (const part of document.cookie.split(';')) {
    const name = part.split('=')[0].trim();
    if (!name) continue;
    document.cookie = `${name}=; Path=/; Max-Age=0`;
    document.cookie = `${name}=; Path=/workspace/w1; Max-Age=0`;
  }
}

beforeEach(() => {
  clearCookies();
  refresh.mockReset();
  window.history.replaceState(null, '', '/workspace/w1/home');
  pathname = '/workspace/w1/home';
  useAuthStore.setState({ user: null, view: null, viewer: null, isAuthenticated: false });
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  clearCookies();
});

describe('LocaleSync (D4, in the browser)', () => {
  it('renders the page again when the person’s choice differs from the page’s language', async () => {
    mounted = await mount(LocaleSync, { platform: null, browser: null });
    expect(refresh).not.toHaveBeenCalled();
    await act(async () => {
      writeLanguageChoice('fr');
    });
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('does not loop when the server still answers the old language', async () => {
    mounted = await mount(LocaleSync, { platform: null, browser: null });
    await act(async () => {
      writeLanguageChoice('fr');
    });
    await act(async () => {
      window.dispatchEvent(new Event('nexus-locale-inputs-changed'));
    });
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('mirrors the account’s language in the cookie, and clears it when the account has none', async () => {
    useAuthStore.setState({ user: { ...ada, language: 'fr' }, isAuthenticated: true });
    mounted = await mount(LocaleSync, { platform: null, browser: null });
    expect(readLanguageChoice()).toBe('fr');
    await act(async () => {
      useAuthStore.setState({ user: { ...ada, language: null } });
    });
    expect(readLanguageChoice()).toBeNull();
  });

  it('follows the organization’s default inside its workspace, then the platform’s outside', async () => {
    mounted = await mount(LocaleSync, { platform: null, browser: null });
    await act(async () => {
      writeOrganizationLanguage('/workspace/w1/home', 'fr');
    });
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(document.cookie).toContain('nexus-org-language=fr');
  });

  it('expects the platform’s default, then the browser’s, when nothing else is set', async () => {
    mounted = await mount(LocaleSync, { platform: 'fr', browser: null });
    expect(refresh).toHaveBeenCalledTimes(1);
    await mounted.unmount();
    refresh.mockReset();
    mounted = await mount(LocaleSync, { platform: null, browser: 'en' });
    expect(refresh).not.toHaveBeenCalled();
  });
});

describe('the language cookies', () => {
  it('scope the organization’s default to the workspace’s own path', () => {
    expect(workspaceBasePath('/workspace/w1/files/a')).toBe('/workspace/w1');
    expect(workspaceBasePath('/org/acme/workspace/w1/home')).toBe('/org/acme/workspace/w1');
    expect(workspaceBasePath('/account/appearance')).toBeNull();
    expect(writeOrganizationLanguage('/account/appearance', 'fr')).toBe(false);
  });

  it('say whether they changed', () => {
    expect(writeLanguageChoice('fr')).toBe(true);
    expect(writeLanguageChoice('fr')).toBe(false);
    expect(writeLanguageChoice(null)).toBe(true);
    expect(readLanguageChoice()).toBeNull();
  });
});
