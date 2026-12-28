import { describe, expect, it } from 'vitest';
import { msg } from '@/i18n/message';
import { featureLabel } from './feature-labels';

describe('featureLabel', () => {
  it('names a known feature with a message of the catalog', () => {
    expect(featureLabel('sheets')).toEqual(msg('settings.organization.workspaces.featureNames.sheets'));
  });

  it('keeps the key of an unknown feature', () => {
    expect(featureLabel('teleport')).toBe('teleport');
  });
});
