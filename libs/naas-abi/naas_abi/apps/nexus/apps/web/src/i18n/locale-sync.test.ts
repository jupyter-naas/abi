// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act } from 'react';
import { clearCookies } from './testing';

const refresh = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ refresh }),
}));

import { mount, type Mounted } from '@/lib/testing/mount';
import { navigation } from '@/lib/view-model';
import { useAuthStore, type User } from '@/stores/auth';
import { markLanguageSaved, readLanguageChoice, writeLanguageChoice } from './locale-cookies';
import { LocaleSync } from './locale-sync';
import { reloadInNewLanguage } from './reload';

const ada: User = { id: 'ada', email: 'ada@example.invalid', name: 'Ada', createdAt: new Date() };
let mounted: Mounted | null = null;

beforeEach(() => {
  clearCookies();
  refresh.mockReset();
  useAuthStore.setState({ user: null, view: null, viewer: null, csrfToken: null, isAuthenticated: false });
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  clearCookies();
  vi.restoreAllMocks();
});

describe('LocaleSync (mirrors the account’s language in the cookie)', () => {
  it('does nothing while the account is not read yet', async () => {
    mounted = await mount(LocaleSync, {});
    expect(readLanguageChoice()).toBeNull();
    expect(refresh).not.toHaveBeenCalled();
  });

  it('waits for the session: the person kept in this browser may hold an older language', async () => {
    writeLanguageChoice('ar');
    useAuthStore.setState({ user: { ...ada, language: null }, isAuthenticated: true });
    mounted = await mount(LocaleSync, {});
    expect(readLanguageChoice()).toBe('ar');
    await act(async () => {
      useAuthStore.setState({ user: { ...ada, language: 'ar' }, csrfToken: 'token' });
    });
    expect(readLanguageChoice()).toBe('ar');
    expect(refresh).not.toHaveBeenCalled();
  });

  it('on a new device, writes the account’s language in the cookie and renders the page again in it', async () => {
    useAuthStore.setState({ user: { ...ada, language: 'fr' }, csrfToken: 'token', isAuthenticated: true });
    mounted = await mount(LocaleSync, {});
    expect(readLanguageChoice()).toBe('fr');
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('clears the cookie when the account has none (Not set)', async () => {
    writeLanguageChoice('fr');
    useAuthStore.setState({ user: { ...ada, language: null }, csrfToken: 'token', isAuthenticated: true });
    mounted = await mount(LocaleSync, {});
    expect(readLanguageChoice()).toBeNull();
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('leaves a page alone when the cookie already is the account’s language', async () => {
    writeLanguageChoice('fr');
    useAuthStore.setState({ user: { ...ada, language: 'fr' }, csrfToken: 'token', isAuthenticated: true });
    mounted = await mount(LocaleSync, {});
    expect(refresh).not.toHaveBeenCalled();
    await act(async () => {
      useAuthStore.setState({ user: { ...ada, language: null } });
    });
    expect(readLanguageChoice()).toBeNull();
  });
});

describe('the language cookies', () => {
  it('say whether the choice changed', () => {
    expect(writeLanguageChoice('fr')).toBe(true);
    expect(writeLanguageChoice('fr')).toBe(false);
    expect(writeLanguageChoice(null)).toBe(true);
    expect(readLanguageChoice()).toBeNull();
  });

  it('note the time of a save, for the server’s cache', () => {
    markLanguageSaved(1766400000000);
    expect(document.cookie).toContain('nexus-language-saved=1766400000000');
  });

  it('keep the note two minutes, not a year', () => {
    const set = vi.spyOn(document, 'cookie', 'set');
    markLanguageSaved(1766400000000);
    expect(set).toHaveBeenCalledWith(expect.stringContaining('Max-Age=120;'));
    set.mockRestore();
  });
});

describe('reloadInNewLanguage', () => {
  it('notes a workspace or organization save, then reloads the page', () => {
    const reload = vi.spyOn(navigation, 'reload').mockImplementation(() => undefined);
    reloadInNewLanguage({ scopeChanged: true });
    expect(document.cookie).toMatch(/nexus-language-saved=\d{13}/);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('notes nothing for the person’s own language: it is a cookie, never cached', () => {
    document.cookie = 'nexus-language-saved=; Max-Age=0; Path=/';
    const reload = vi.spyOn(navigation, 'reload').mockImplementation(() => undefined);
    reloadInNewLanguage({ scopeChanged: false });
    expect(document.cookie).not.toContain('nexus-language-saved');
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
