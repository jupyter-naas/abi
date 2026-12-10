import { describe, expect, it } from 'vitest';
import {
  NEW_ORGANIZATIONS_TARGET,
  PLATFORM_TARGET,
  isOrgOfferTarget,
  isOrgTarget,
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
});
