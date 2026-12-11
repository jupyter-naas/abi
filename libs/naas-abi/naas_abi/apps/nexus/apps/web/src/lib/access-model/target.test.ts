import { describe, expect, it } from 'vitest';
import {
  NEW_ORGANIZATIONS_TARGET,
  PLATFORM_TARGET,
  isOrgOfferTarget,
  isOrgTarget,
  listsEveryItem,
  orgIdOf,
  orgTarget,
  targetApiPath,
} from './target';

describe('the target of Access › Features, Services and Modules', () => {
  it('is a workspace by its id, or an organization (org:<id>), each answered at its own API', () => {
    expect(targetApiPath('ws-1')).toBe('/api/workspaces/ws-1');
    expect(orgTarget('acme')).toBe('org:acme');
    expect(isOrgTarget(orgTarget('acme'))).toBe(true);
    expect(isOrgTarget('ws-1')).toBe(false);
    expect(targetApiPath(orgTarget('acme'))).toBe('/api/organizations/acme');
  });

  it('is the platform, or the offer new organizations copy, answered under /api/platform', () => {
    expect(targetApiPath(PLATFORM_TARGET)).toBe('/api/platform');
    expect(targetApiPath(NEW_ORGANIZATIONS_TARGET)).toBe('/api/platform/default-organization');
    // Edited as an organization's offer is: every module and feature listed.
    expect(isOrgOfferTarget(NEW_ORGANIZATIONS_TARGET)).toBe(true);
    expect(isOrgOfferTarget(orgTarget('acme'))).toBe(true);
    expect(isOrgOfferTarget('ws-1')).toBe(false);
    expect(isOrgTarget(NEW_ORGANIZATIONS_TARGET)).toBe(false);
  });

  it("is one organization's access, the same API for Organization and Platform settings", () => {
    expect(targetApiPath(orgTarget('a c'))).toBe('/api/organizations/a%20c');
    expect([orgIdOf(orgTarget('acme')), orgIdOf('ws-1'), orgIdOf(PLATFORM_TARGET)]).toEqual([
      'acme',
      null,
      null,
    ]);
    // Nothing above an organization's access: it lists every module, as the platform's offers
    // do; a workspace shows what its organization's access allows.
    expect(listsEveryItem(orgTarget('acme'))).toBe(true);
    expect(listsEveryItem(NEW_ORGANIZATIONS_TARGET)).toBe(true);
    expect(listsEveryItem(PLATFORM_TARGET)).toBe(true);
    expect(listsEveryItem('ws-1')).toBe(false);
  });
});
