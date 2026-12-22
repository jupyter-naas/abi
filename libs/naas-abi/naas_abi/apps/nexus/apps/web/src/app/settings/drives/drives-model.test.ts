import { describe, expect, it } from 'vitest';
import { msg } from '@/i18n/message';
import {
  driveLocationText,
  errorText,
  PLATFORM_DRIVES_PATH,
  type PlatformDrive,
} from './drives-model';

const FILE_SYSTEM: PlatformDrive = {
  id: 'file-system',
  name: 'File System',
  type: 'Object storage',
  provider: 'MinIO (S3-compatible)',
  adapter: 's3',
  location: [
    { label: 'bucket', value: 'abi' },
    { label: 'prefix', value: 'datastore' },
  ],
  status: 'reachable',
};

describe('drives model', () => {
  it('lives at /settings/drives', () => {
    expect(PLATFORM_DRIVES_PATH).toBe('/settings/drives');
  });

  it('reads the location as its labelled parts', () => {
    expect(driveLocationText(FILE_SYSTEM)).toBe('bucket abi, prefix datastore');
    expect(driveLocationText({ ...FILE_SYSTEM, location: [] })).toBe('');
  });

  it('words a refusal', () => {
    expect(errorText(403, null)).toEqual(msg('settings.platform.drives.forbidden'));
    expect(errorText(500, { detail: 'boom' })).toBe('boom');
    expect(errorText(0, null)).toEqual(msg('settings.platform.api.noAnswer'));
    expect(errorText(502, null)).toEqual(msg('settings.platform.api.answered', { status: 502 }));
  });
});
