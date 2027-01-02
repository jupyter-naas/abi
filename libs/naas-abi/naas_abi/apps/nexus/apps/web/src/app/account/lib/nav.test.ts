import { describe, expect, it } from 'vitest';
import { testTranslator } from '@/i18n/testing';
import { accountSettingsNav } from './nav';

describe('Account menu', () => {
  it('lists every account page there is', () => {
    const t = testTranslator('en');
    const nav = accountSettingsNav((id) => t(`shell.accountNav.${id}`));
    expect(nav.map((item) => [item.href, item.label])).toEqual([
      ['/account/profile', 'Profile'],
      ['/account/appearance', 'Appearance'],
      ['/account/api-keys', 'API Keys'],
      ['/account/connections', 'Connections'],
      ['/account/usage', 'Usage'],
    ]);
  });
});
