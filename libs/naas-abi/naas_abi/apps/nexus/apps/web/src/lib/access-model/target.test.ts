import { describe, expect, it } from 'vitest';
import {
  NEW_ORGANIZATIONS_TARGET,
  PLATFORM_TARGET,
  isOrgLimitTarget,
  isOrgOfferTarget,
  isOrgTarget,
  listsEveryItem,
  orgIdOf,
  orgLimitTarget,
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

  it("is an organization's own offer, or the platform's limit on it, each at its own API (#1912)", () => {
    expect(orgLimitTarget('acme')).toBe('org-limit:acme');
    expect(targetApiPath(orgLimitTarget('acme'))).toBe('/api/platform/organizations/acme');
    expect(targetApiPath(orgTarget('a c'))).toBe('/api/organizations/a%20c');
    expect(isOrgTarget(orgLimitTarget('acme')) && isOrgLimitTarget(orgLimitTarget('acme'))).toBe(true);
    expect(isOrgLimitTarget(orgTarget('acme'))).toBe(false);
    expect([orgIdOf(orgTarget('acme')), orgIdOf(orgLimitTarget('acme')), orgIdOf('ws-1')]).toEqual([
      'acme',
      'acme',
      null,
    ]);
    // The platform's offers list every module; an organization's own shows the limit above it.
    expect(listsEveryItem(orgLimitTarget('acme'))).toBe(true);
    expect(listsEveryItem(NEW_ORGANIZATIONS_TARGET)).toBe(true);
    expect(listsEveryItem(orgTarget('acme'))).toBe(false);
    expect(listsEveryItem('ws-1')).toBe(false);
  });
});
