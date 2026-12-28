import { describe, expect, it } from 'vitest';
import { testTranslator } from '@/i18n/testing';
import { ACCOUNT_SECTIONS, accountSettingsNav } from './nav';

const t = testTranslator('en');
const label = (id: (typeof ACCOUNT_SECTIONS)[number]['id']) => t(`shell.accountNav.${id}`);
const labels = (items: { label: string }[]) => items.map((item) => item.label);

describe('Account menu', () => {
  it('lists every account page there is', () => {
    const nav = accountSettingsNav(label, { notifications: true, machines: true, logins: true });
    expect(nav.map((item) => [item.href, item.label])).toEqual([
      ['/account/profile', 'Profile'],
      ['/account/appearance', 'Appearance'],
      ['/account/api-keys', 'API Keys'],
      ['/account/usage', 'Usage'],
      ['/account/notifications', 'Notifications'],
      ['/account/machines', 'Machines'],
      ['/account/logins', 'Logins'],
    ]);
  });
});

describe('the pages of a feature', () => {
  const base = ['Profile', 'Appearance', 'API Keys', 'Usage'];

  it('lists Notifications only when the platform offers it', () => {
    expect(labels(accountSettingsNav(label))).toEqual(base);
    expect(labels(accountSettingsNav(label, { notifications: false }))).toEqual(base);
    expect(labels(accountSettingsNav(label, { notifications: true }))).toEqual([...base, 'Notifications']);
  });

  it('lists Machines only when the platform offers it', () => {
    expect(labels(accountSettingsNav(label, { machines: true }))).toEqual([...base, 'Machines']);
    expect(labels(accountSettingsNav(label, { notifications: true, machines: true }))).toEqual([
      ...base,
      'Notifications',
      'Machines',
    ]);
  });

  it('lists Logins only when the platform offers it', () => {
    expect(labels(accountSettingsNav(label, { logins: true }))).toEqual([...base, 'Logins']);
    expect(labels(accountSettingsNav(label, { machines: true, logins: true }))).toEqual([
      ...base,
      'Machines',
      'Logins',
    ]);
  });
});
