import { describe, expect, it } from 'vitest';
import { blockedSectionLabel } from './feature-labels';

describe('blockedSectionLabel', () => {
  it('names the section of a blocked workspace path', () => {
    expect(blockedSectionLabel('/workspace/ws-1/sheets')).toBe('Sheets');
    expect(blockedSectionLabel('/workspace/ws-1/files/some/folder?x=1')).toBe('Files');
  });

  it('has no name for a path outside a known section', () => {
    expect(blockedSectionLabel(null)).toBeNull();
    expect(blockedSectionLabel('/workspace/ws-1')).toBeNull();
    expect(blockedSectionLabel('/settings/users')).toBeNull();
  });
});
