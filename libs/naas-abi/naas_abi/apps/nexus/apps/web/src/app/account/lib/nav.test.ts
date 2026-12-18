import { describe, expect, it } from 'vitest';
import { accountSettingsNav } from './nav';

describe('Account menu', () => {
  it('lists every account page there is', () => {
    expect(accountSettingsNav.map((item) => item.href)).toEqual([
      '/account/profile',
      '/account/appearance',
      '/account/api-keys',
      '/account/security',
    ]);
  });
});
