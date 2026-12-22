import { describe, expect, it } from 'vitest';
import { languageScope } from './request-scope';

describe('languageScope (#2186)', () => {
  it('the sign-in page without an organization follows the browser', () => {
    expect(languageScope('/auth/login')).toEqual({ kind: 'sign-in', organizationSlug: null });
    expect(languageScope('/auth/callback')).toEqual({ kind: 'sign-in', organizationSlug: null });
    expect(languageScope('/login')).toEqual({ kind: 'sign-in', organizationSlug: null });
  });

  it('an organization’s sign-in page follows that organization', () => {
    expect(languageScope('/org/acme/auth/login')).toEqual({ kind: 'sign-in', organizationSlug: 'acme' });
    expect(languageScope('/org/acme/login')).toEqual({ kind: 'sign-in', organizationSlug: 'acme' });
  });

  it('a workspace page follows the workspace, with or without its organization in the address', () => {
    expect(languageScope('/workspace/ws-1/home')).toEqual({ kind: 'workspace', workspace: 'ws-1' });
    expect(languageScope('/workspace/ws-1')).toEqual({ kind: 'workspace', workspace: 'ws-1' });
    expect(languageScope('/org/acme/workspace/ws-1/chat')).toEqual({ kind: 'workspace', workspace: 'ws-1' });
    expect(languageScope('/workspace/a%20b/files')).toEqual({ kind: 'workspace', workspace: 'a b' });
  });

  it('an organization’s pages follow that organization', () => {
    expect(languageScope('/organizations/org-1/settings/general')).toEqual({ kind: 'organization', by: 'id', key: 'org-1' });
    expect(languageScope('/org/acme/workspace')).toEqual({ kind: 'organization', by: 'slug', key: 'acme' });
    expect(languageScope('/org/acme')).toEqual({ kind: 'organization', by: 'slug', key: 'acme' });
  });

  it('everything else is outside a workspace: the last one opened applies', () => {
    for (const path of ['/', '/account/appearance', '/settings/users', '/no-workspace', '']) {
      expect(languageScope(path)).toEqual({ kind: 'elsewhere' });
    }
  });

  it('ignores a query string and a fragment', () => {
    expect(languageScope('/workspace/ws-1/home?x=1#y')).toEqual({ kind: 'workspace', workspace: 'ws-1' });
  });
});
