import { describe, expect, it } from 'vitest';

import { accountSettingsNavFor, accountSettingsNavVisible } from './nav';

const labels = (items: { label: string }[]) => items.map((item) => item.label);

describe('accountSettingsNavFor', () => {
  it('lists Notifications only when the platform offers it', () => {
    expect(labels(accountSettingsNavFor())).toEqual(['Profile', 'Appearance']);
    expect(labels(accountSettingsNavFor({ notifications: false }))).toEqual(['Profile', 'Appearance']);
    expect(labels(accountSettingsNavFor({ notifications: true }))).toEqual(['Profile', 'Appearance', 'Notifications']);
  });

  it('lists Machines only when the platform offers it', () => {
    expect(labels(accountSettingsNavFor({ machines: true }))).toEqual(['Profile', 'Appearance', 'Machines']);
    expect(labels(accountSettingsNavFor({ notifications: true, machines: true }))).toEqual([
      'Profile',
      'Appearance',
      'Notifications',
      'Machines',
    ]);
  });

  it('keeps the static list as the default, with no feature', () => {
    expect(accountSettingsNavVisible).toEqual(accountSettingsNavFor());
  });
});
