import { describe, expect, it } from 'vitest';
import { ORG, WS } from '../access-fixtures';
import { ownedByText, ownerHref, ownerText } from './policy-owners';
import { say } from '../text.testkit';

const ownerLabel = (scope: string | null, names?: Record<string, string>) => say(ownerText(scope, names));

describe('policy owners', () => {
  it('names an owner by its containers, what it sits in between parentheses', () => {
    expect(ownerLabel('abi:')).toBe('Platform');
    expect(ownerLabel(null)).toBe('Platform');
    expect(ownerLabel(ORG)).toBe('Organization acme');
    expect(ownerLabel(WS)).toBe('Workspace ws-1 (acme)');
    expect(ownerLabel(WS, { [WS]: 'Alpha', [ORG]: 'Acme' })).toBe('Workspace Alpha (Acme)');
    expect(ownerLabel(`${WS}/crm:project/p1`, { [WS]: 'Alpha' })).toBe('Project p1 (Alpha, acme)');
    expect(say(ownedByText(WS, { [WS]: 'Alpha', [ORG]: 'Acme' }))).toBe('Owned by workspace Alpha (Acme)');
    expect(say(ownedByText('abi:'))).toBe('Owned by the platform');
    expect(say(ownedByText(`${WS}/crm:project/p1`, { [WS]: 'Alpha' }))).toBe('Owned by project p1 (Alpha, acme)');
  });

  it('links to the policy’s page at its owner, Policies with none named', () => {
    expect(ownerHref('abi:', 'pol_1')).toBe('/settings/access/policies/pol_1');
    expect(ownerHref(ORG, 'pol_1')).toBe('/organizations/acme/settings/policies/pol_1');
    expect(ownerHref(WS, 'pol_1')).toBe('/workspace/ws-1/settings/policies/pol_1');
    expect(ownerHref('abi:nexus:workspace/solo')).toBe('/workspace/solo/settings/policies');
    // A container another module declares has no settings page.
    expect(ownerHref(`${WS}/crm:project/p1`, 'pol_1')).toBeNull();
  });
});
