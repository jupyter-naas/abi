// @vitest-environment jsdom
/**
 * The wallpaper editor of Workspace › General (#2067): opening on an external wallpaper neither
 * scrolls the page to its URL field nor stages it (nothing to save until the user acts), and a
 * plain wheel over the preview leaves the framing alone (Ctrl + scroll zooms).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, createElement } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';

const API = vi.hoisted(() => ({
  stage: vi.fn(async () => 'draft.png'),
  draft: vi.fn(async () => new Blob(['img'], { type: 'image/png' })),
}));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
vi.mock('@/lib/home-background', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/home-background')>()),
  stageBackgroundImage: API.stage,
  fetchBackgroundDraft: API.draft,
  discardBackgroundDraft: vi.fn(async () => undefined),
}));

import { BackgroundImageEditor } from './background-image-editor';

let mounted: Mounted | null = null;
let dirty: boolean[] = [];
beforeEach(() => {
  dirty = [];
  API.stage.mockClear();
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:preview', revokeObjectURL: () => undefined }));
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

function Editor({ current }: { current?: string }) {
  return createElement(BackgroundImageEditor, {
    open: true,
    workspaceId: 'ws-1',
    currentBackgroundUrl: current,
    onClose: () => undefined,
    onSaved: () => undefined,
    onDirtyChange: (value: boolean) => dirty.push(value),
  });
}

const zoom = () => mounted!.host.querySelector('span.tabular-nums')?.textContent;
const preview = () => mounted!.host.querySelector('[role="img"]') as HTMLElement;

describe('BackgroundImageEditor (#2067)', () => {
  it('opens on an external wallpaper without taking the focus or staging it', async () => {
    mounted = await mount(Editor, { current: 'https://images.example.org/wallpaper.jpg' });
    await mounted.flush();
    const field = mounted.host.querySelector('input[aria-label="Image URL"]') as HTMLInputElement;
    expect(field?.value).toBe('https://images.example.org/wallpaper.jpg');
    // A focused field scrolls the page down to it: the page opens at its top instead.
    expect(document.activeElement).not.toBe(field);
    // Nothing is staged, nothing waits to be saved.
    expect(API.stage).not.toHaveBeenCalled();
    expect(dirty).not.toContain(true);
  });

  it('focuses the URL field when the user picks From URL', async () => {
    mounted = await mount(Editor, {});
    await mounted.flush();
    const fromUrl = [...mounted.host.querySelectorAll('button[role="tab"]')].find((b) => b.textContent === 'From URL')!;
    await mounted.click(fromUrl);
    expect(document.activeElement).toBe(mounted.host.querySelector('input[aria-label="Image URL"]'));
  });

  it('leaves the framing alone on a plain wheel; Ctrl + scroll zooms', async () => {
    mounted = await mount(Editor, {});
    await mounted.flush();
    const input = mounted.host.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(['img'], 'wall.png', { type: 'image/png' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    await act(async () => {
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    await mounted.flush();
    expect(zoom()).toBe('100%');

    await act(async () => {
      preview().dispatchEvent(new WheelEvent('wheel', { deltaY: -120, bubbles: true, cancelable: true }));
    });
    expect(zoom()).toBe('100%');

    await act(async () => {
      preview().dispatchEvent(new WheelEvent('wheel', { deltaY: -120, ctrlKey: true, bubbles: true, cancelable: true }));
    });
    expect(zoom()).toBe('113%');
  });

  it('does not zoom an external wallpaper shown as it is: the wheel scrolls until it is loaded', async () => {
    mounted = await mount(Editor, { current: 'https://images.example.org/wallpaper.jpg' });
    await mounted.flush();
    await act(async () => {
      preview().dispatchEvent(new WheelEvent('wheel', { deltaY: -120, ctrlKey: true, bubbles: true, cancelable: true }));
    });
    expect(zoom()).toBe('100%');
  });
});
