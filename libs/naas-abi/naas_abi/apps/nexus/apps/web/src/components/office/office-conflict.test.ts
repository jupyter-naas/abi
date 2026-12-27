// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { testTranslator } from '@/i18n/testing';
import { OfficeConflictNotice } from './office-conflict';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('the conflict of a save', () => {
  it.each(['en', 'fr'] as const)('says what happened and offers the two versions (%s)', async (locale) => {
    const onLoadLatest = vi.fn();
    const onKeepMine = vi.fn();
    mounted = await mount(
      OfficeConflictNotice,
      { noun: 'workbook', busy: false, onLoadLatest, onKeepMine },
      { locale },
    );
    const t = testTranslator(locale);
    expect(mounted.host.textContent).toBe(
      t('documents.office.conflict.message', { noun: 'workbook' }) +
        t('documents.office.conflict.loadLatest') +
        t('documents.office.conflict.keepMine'),
    );

    await mounted.click(mounted.host.querySelector('[data-action="load-latest"]'));
    expect(onLoadLatest).toHaveBeenCalledTimes(1);
    expect(onKeepMine).not.toHaveBeenCalled();
    await mounted.click(mounted.host.querySelector('[data-action="keep-mine"]'));
    expect(onKeepMine).toHaveBeenCalledTimes(1);
  });

  it('waits while a version is being loaded or saved', async () => {
    mounted = await mount(OfficeConflictNotice, {
      noun: 'document',
      busy: true,
      onLoadLatest: vi.fn(),
      onKeepMine: vi.fn(),
    });
    const buttons = [...mounted.host.querySelectorAll('button')];
    expect(buttons.map((button) => button.disabled)).toEqual([true, true]);
  });
});
