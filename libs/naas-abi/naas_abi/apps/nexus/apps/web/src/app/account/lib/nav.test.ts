import { describe, expect, it } from 'vitest';
import { accountSettingsNavVisible } from './nav';

describe('Account menu', () => {
  it('lists the profile, the appearance and the API keys, and hides the unfinished sections', () => {
    expect(accountSettingsNavVisible.map((item) => item.href)).toEqual([
      '/account/profile',
      '/account/appearance',
      '/account/api-keys',
    ]);
  });
});
