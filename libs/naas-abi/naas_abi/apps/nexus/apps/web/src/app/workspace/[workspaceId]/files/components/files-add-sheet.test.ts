// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { FilesAddSheet } from './files-add-sheet';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

describe("Files' add sheet", () => {
  it("is the kit's dialog, and a choice closes it before it runs", async () => {
    const calls: string[] = [];
    const onClose = vi.fn(() => calls.push('close'));
    mounted = await mount(FilesAddSheet, {
      open: true,
      onClose,
      onNewFile: () => calls.push('file'),
      onNewFolder: () => calls.push('folder'),
      onUpload: () => calls.push('upload'),
    });
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog?.getAttribute('aria-label')).toBe('Add');
    const upload = [...dialog!.querySelectorAll('button')].find((b) => b.textContent === 'Upload files');
    await mounted.click(upload ?? null);
    expect(calls).toEqual(['close', 'upload']);
  });

  it('renders nothing closed', async () => {
    mounted = await mount(FilesAddSheet, {
      open: false,
      onClose: () => undefined,
      onNewFile: () => undefined,
      onNewFolder: () => undefined,
      onUpload: () => undefined,
    });
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  });
});
