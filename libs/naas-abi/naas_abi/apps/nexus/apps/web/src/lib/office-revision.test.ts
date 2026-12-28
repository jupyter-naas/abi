import { describe, expect, it, vi } from 'vitest';

import { createOfficeRevision, OfficeConflictError, officeConflict } from './office-revision';

describe('officeConflict', () => {
  it('reads the conflict of a refused write', () => {
    const error = officeConflict(409, { conflict: true, base: 'c2', message: 'changed' });
    expect(error).toBeInstanceOf(OfficeConflictError);
    expect(error).toMatchObject({ current: 'c2', message: 'changed' });
  });

  it('leaves every other failure alone', () => {
    expect(officeConflict(409, 'already exists')).toBeNull();
    expect(officeConflict(409, { message: 'already exists' })).toBeNull();
    expect(officeConflict(500, { conflict: true, base: 'c2' })).toBeNull();
    expect(officeConflict(422, undefined)).toBeNull();
  });
});

describe('createOfficeRevision', () => {
  it('follows loads and saves', () => {
    const revision = createOfficeRevision();
    revision.load('c1');
    const saved = revision.saving();
    expect(revision.base()).toBe('c1');
    saved('c2');
    expect(revision.base()).toBe('c2');
    revision.saving()(undefined);
    expect(revision.base()).toBe('c2');
  });

  it('ignores a save that ends after a load: the screen shows the loaded version', () => {
    const revision = createOfficeRevision();
    revision.load('c1');
    const saved = revision.saving();
    revision.load('c1');
    saved('c2');
    expect(revision.base()).toBe('c1');
  });

  it('holds a conflict until the latest version is loaded', () => {
    const onConflict = vi.fn();
    const revision = createOfficeRevision(onConflict);
    revision.load('c1');
    expect(revision.refused(new Error('offline'))).toBe(false);
    expect(revision.inConflict()).toBe(false);

    expect(revision.refused(new OfficeConflictError('', 'c2'))).toBe(true);
    expect(revision.inConflict()).toBe(true);
    expect(revision.base()).toBe('c1');
    expect(onConflict).toHaveBeenLastCalledWith(true);

    revision.load('c2');
    expect(revision.inConflict()).toBe(false);
    expect(onConflict).toHaveBeenLastCalledWith(false);
  });

  it('saves mine over the version the conflict named, and conflicts again if it moved on', () => {
    const revision = createOfficeRevision();
    revision.load('c1');
    revision.refused(new OfficeConflictError('', 'c2'));
    revision.keepMine();
    expect(revision.base()).toBe('c2');
    expect(revision.inConflict()).toBe(false);
    revision.refused(new OfficeConflictError('', 'c3'));
    expect(revision.inConflict()).toBe(true);
    revision.keepMine();
    expect(revision.base()).toBe('c3');
  });
});
