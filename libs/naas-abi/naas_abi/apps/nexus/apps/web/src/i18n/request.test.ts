import { beforeEach, describe, expect, it, vi } from 'vitest';

type Jar = Record<string, string>;
let jar: Jar = {};
let requestHeaders: Record<string, string> = {};

vi.mock('next/headers', () => ({
  cookies: async () => ({ get: (name: string) => (name in jar ? { value: jar[name] } : undefined) }),
  headers: async () => ({ get: (name: string) => requestHeaders[name.toLowerCase()] ?? null }),
}));
vi.mock('next-intl/server', () => ({ getRequestConfig: (fn: unknown) => fn }));

const languages: Record<string, string> = {};
vi.mock('./scope-language', async () => ({
  ...(await vi.importActual<typeof import('./scope-language')>('./scope-language')),
  workspaceLanguage: vi.fn(async (workspace: string) => languages[`ws:${workspace}`] ?? null),
  organizationLanguage: vi.fn(async (by: string, key: string) => languages[`org:${by}:${key}`] ?? null),
}));

import { readLocaleInputs } from './request';
import { resolveLocale } from './resolve';
import { organizationLanguage, workspaceLanguage } from './scope-language';

beforeEach(() => {
  jar = {};
  requestHeaders = {};
  for (const key of Object.keys(languages)) delete languages[key];
  vi.mocked(workspaceLanguage).mockClear();
  vi.mocked(organizationLanguage).mockClear();
});

async function request(path: string, cookies: Jar = {}, headers: Record<string, string> = {}) {
  jar = cookies;
  requestHeaders = { 'x-nexus-pathname': path, ...headers };
  const inputs = await readLocaleInputs();
  return { inputs, locale: resolveLocale({ ...inputs, pseudoEnabled: false }) };
}

describe('the language of a request (#2186)', () => {
  it('inside a workspace: the person’s choice, else the workspace’s language', async () => {
    languages['ws:ws-1'] = 'fr';
    expect((await request('/workspace/ws-1/home')).locale).toBe('fr');
    expect((await request('/workspace/ws-1/home', { 'nexus-language': 'en' })).locale).toBe('en');
    expect(vi.mocked(workspaceLanguage)).toHaveBeenCalled();
  });

  it('an organization’s address reads the same workspace', async () => {
    languages['ws:ws-1'] = 'fr';
    expect((await request('/org/acme/workspace/ws-1/chat')).locale).toBe('fr');
  });

  it('the browser’s language does not count inside a workspace', async () => {
    languages['ws:ws-1'] = 'en';
    expect((await request('/workspace/ws-1/home', {}, { 'accept-language': 'fr' })).locale).toBe('en');
  });

  it('the organization’s settings pages follow that organization', async () => {
    languages['org:id:org-1'] = 'fr';
    expect((await request('/organizations/org-1/settings/general')).locale).toBe('fr');
    expect((await request('/organizations/org-1/settings/general', { 'nexus-language': 'en' })).locale).toBe('en');
  });

  it('outside a workspace: the last workspace opened, else English', async () => {
    languages['ws:ws-7'] = 'fr';
    expect((await request('/account/appearance', { 'nexus-last-workspace': 'ws-7' })).locale).toBe('fr');
    expect((await request('/settings/users', { 'nexus-last-workspace': 'ws-unknown' })).locale).toBe('en');
    expect((await request('/account/appearance')).locale).toBe('en');
  });

  it('the sign-in page without an organization follows the browser, whatever the cookies say', async () => {
    languages['ws:ws-7'] = 'en';
    const page = await request('/auth/login', { 'nexus-language': 'en', 'nexus-last-workspace': 'ws-7' }, { 'accept-language': 'fr-CA,fr;q=0.9' });
    expect(page.locale).toBe('fr');
    expect((await request('/auth/login', {}, { 'accept-language': 'de' })).locale).toBe('en');
  });

  it('an organization’s sign-in page follows that organization', async () => {
    languages['org:slug:acme'] = 'fr';
    expect((await request('/org/acme/auth/login', {}, { 'accept-language': 'en' })).locale).toBe('fr');
  });

  it('asks again for the page once this browser saved a language (the stamp is in the request)', async () => {
    languages['ws:ws-1'] = 'fr';
    await request('/workspace/ws-1/home', { 'nexus-language-saved': '1766400000000' });
    expect(vi.mocked(workspaceLanguage)).toHaveBeenCalledWith('ws-1', '1766400000000');
    await request('/workspace/ws-1/home', { 'nexus-language-saved': 'not a time' });
    expect(vi.mocked(workspaceLanguage)).toHaveBeenLastCalledWith('ws-1', null);
  });

  it('asks nothing of the API for a page without a path (the middleware did not run)', async () => {
    expect((await request('', {})).locale).toBe('en');
    expect(vi.mocked(workspaceLanguage)).not.toHaveBeenCalled();
  });
});
