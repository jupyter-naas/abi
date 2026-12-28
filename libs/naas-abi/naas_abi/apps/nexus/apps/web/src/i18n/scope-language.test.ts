import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { organizationLanguage, resetLanguageBackoff, savedStamp, workspaceLanguage } from './scope-language';

const calls: { url: string; init: RequestInit & { next?: { revalidate?: number } } }[] = [];
let answer: () => Response | Promise<Response>;

beforeEach(() => {
  calls.length = 0;
  resetLanguageBackoff();
  answer = () => Response.json({ language: 'fr' });
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    return answer();
  }));
});

afterEach(() => vi.unstubAllGlobals());

describe('the language of a workspace or an organization, as the web server reads it (#2186)', () => {
  it('reads the public route of a workspace and of an organization (an id or a slug)', async () => {
    expect(await workspaceLanguage('ws-1', null)).toBe('fr');
    expect(await organizationLanguage('org-1', null)).toBe('fr');
    expect(await organizationLanguage('acme', null)).toBe('fr');
    expect(calls.map((c) => new URL(c.url).pathname)).toEqual([
      '/api/workspaces/ws-1/language',
      '/api/organizations/org-1/language',
      '/api/organizations/acme/language',
    ]);
  });

  it('caches each answer for a minute and gives up after two seconds', async () => {
    await workspaceLanguage('ws-2', null);
    expect(calls[0].init.next).toEqual({ revalidate: 60 });
    expect(calls[0].init.signal).toBeInstanceOf(AbortSignal);
  });

  it('sends no credential: the routes are public', async () => {
    await workspaceLanguage('ws-3', null);
    expect(calls[0].init.headers).toBeUndefined();
    expect(calls[0].init.credentials).toBeUndefined();
  });

  it('puts the time of the last save in the address, so a save is not served from before it', async () => {
    await workspaceLanguage('ws-1', null);
    await organizationLanguage('org-1', '1766400000000');
    expect(calls[0].url).toMatch(/\/api\/workspaces\/ws-1\/language$/);
    expect(calls[1].url).toMatch(/\/api\/organizations\/org-1\/language\?v=1766400000000$/);
  });

  it('reads a stamp only when it is a time: it goes into a URL', () => {
    expect(savedStamp('1766400000000')).toBe('1766400000000');
    for (const bad of ['', null, undefined, 'x', '1;2', '12 34', '../..', '1'.repeat(30)]) {
      expect(savedStamp(bad)).toBeNull();
    }
  });

  it('encodes what names the workspace', async () => {
    await workspaceLanguage('a b/../c', null);
    expect(calls[0].url).toContain('/api/workspaces/a%20b%2F..%2Fc/language');
  });

  it('answers null for what is not a language code (whether Nexus has it is for resolveLocale)', async () => {
    answer = () => Response.json({ language: 'spanish' });
    expect(await workspaceLanguage('ws-4', null)).toBeNull();
  });

  it('answers null when the API fails, and does not ask again for a few seconds', async () => {
    answer = () => new Response('boom', { status: 500 });
    expect(await workspaceLanguage('ws-5', null)).toBeNull();
    expect(calls).toHaveLength(1);
    answer = () => Response.json({ language: 'fr' });
    expect(await workspaceLanguage('ws-6', null)).toBeNull();
    expect(calls).toHaveLength(1);
    resetLanguageBackoff();
    expect(await workspaceLanguage('ws-7', null)).toBe('fr');
  });

  it('answers null when the API cannot be reached', async () => {
    answer = () => {
      throw new TypeError('fetch failed');
    };
    expect(await organizationLanguage('org-9', null)).toBeNull();
  });
});
