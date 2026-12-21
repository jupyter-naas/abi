import { describe, expect, it } from 'vitest';

import { accountSettingsNav, accountSettingsNavFor, accountSettingsNavVisible } from './nav';

const labels = (items: { label: string }[]) => items.map((item) => item.label);

describe('Account menu', () => {
  it('lists every account page there is', () => {
    expect(accountSettingsNav.map((item) => item.href)).toEqual([
      '/account/profile',
      '/account/appearance',
      '/account/api-keys',
      '/account/usage',
      '/account/notifications',
      '/account/machines',
      '/account/logins',
    ]);
  });
});

describe('accountSettingsNavFor', () => {
  const base = ['Profile', 'Appearance', 'API Keys', 'Usage'];

  it('lists Notifications only when the platform offers it', () => {
    expect(labels(accountSettingsNavFor())).toEqual(base);
    expect(labels(accountSettingsNavFor({ notifications: false }))).toEqual(base);
    expect(labels(accountSettingsNavFor({ notifications: true }))).toEqual([...base, 'Notifications']);
  });

  it('lists Machines only when the platform offers it', () => {
    expect(labels(accountSettingsNavFor({ machines: true }))).toEqual([...base, 'Machines']);
    expect(labels(accountSettingsNavFor({ notifications: true, machines: true }))).toEqual([
      ...base,
      'Notifications',
      'Machines',
    ]);
  });

  it('lists Logins only when the platform offers it', () => {
    expect(labels(accountSettingsNavFor({ logins: true }))).toEqual([...base, 'Logins']);
    expect(labels(accountSettingsNavFor({ machines: true, logins: true }))).toEqual([
      ...base,
      'Machines',
      'Logins',
    ]);
  });

  it('keeps the static list as the default, with no feature', () => {
    expect(accountSettingsNavVisible).toEqual(accountSettingsNavFor());
  });
});
