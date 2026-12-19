// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, createElement, Fragment, useEffect, useState } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: () => undefined }), usePathname: () => '/settings/theme' }));

import { escapeLeavesSettings } from '@/components/settings/settings-shell-header';
import { Dialog } from './dialog';
import { ConfirmDialog, PromptDialog } from './dialogs';

let mounted: Mounted | null = null;

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

function press(key: string, init: KeyboardEventInit = {}, target: Element | null = document.activeElement) {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init });
  (target ?? document.body).dispatchEvent(event);
  return event;
}

/** A settings page: its Escape handler is on the window first (the layout mounts before any dialog). */
function SettingsPage({ onBack, onClose }: { onBack: () => void; onClose: () => void }) {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const leave = (event: KeyboardEvent) => {
      if (!escapeLeavesSettings(event)) return;
      event.preventDefault();
      onBack();
    };
    window.addEventListener('keydown', leave);
    setReady(true);
    return () => window.removeEventListener('keydown', leave);
  }, [onBack]);
  return ready
    ? createElement(Dialog, {
        title: 'Cancel run?',
        onClose,
        footer: createElement('button', { type: 'button' }, 'Keep running'),
      })
    : null;
}

describe('Dialog', () => {
  it('closes on Escape on a settings page instead of leaving Settings', async () => {
    const onBack = vi.fn();
    const onClose = vi.fn();
    mounted = await mount(SettingsPage, { onBack, onClose });
    // Focus is on a footer button, not a field: the case that used to leave Settings.
    expect(document.activeElement?.textContent).toBe('Keep running');
    await act(async () => void press('Escape'));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(onBack).not.toHaveBeenCalled();
    expect(document.querySelector('[role="dialog"]')?.getAttribute('data-state')).toBe('open');
  });

  it('answers Escape in the topmost dialog only when two are stacked', async () => {
    const outer = vi.fn();
    const inner = vi.fn();
    mounted = await mount(
      () =>
        createElement(
          Fragment,
          null,
          createElement(Dialog, { title: 'Task', onClose: outer }, createElement('button', { type: 'button' }, 'Delete')),
          createElement(Dialog, { title: 'Delete the task?', onClose: inner }, createElement('button', { type: 'button' }, 'Cancel'))
        ),
      {}
    );
    await act(async () => void press('Escape'));
    expect(inner).toHaveBeenCalledTimes(1);
    expect(outer).not.toHaveBeenCalled();
  });

  it('is a bottom sheet on a phone, and the whole screen when full', async () => {
    mounted = await mount(() => createElement(Dialog, { title: 'Rename', onClose: () => undefined }), {});
    const panel = document.querySelector('[role="dialog"]') as HTMLElement;
    expect(panel.parentElement?.className).toContain('max-md:items-end');
    expect(panel.className).toContain('max-md:max-w-none');
    expect(panel.className).toContain('max-md:max-h-[90dvh]');
    expect(panel.className).toContain('max-w-md');
    await mounted.unmount();

    mounted = await mount(() => createElement(Dialog, { title: 'Editor', size: 'full', onClose: () => undefined }), {});
    const full = document.querySelector('[role="dialog"]') as HTMLElement;
    expect(full.className).toContain('phone:h-[100dvh]');
    expect(full.className).not.toContain('max-md:max-h-[90dvh]');
    expect(full.className).not.toContain('100vh');
  });

  it('full takes the whole screen of a phone held either way up', async () => {
    mounted = await mount(() => createElement(Dialog, { title: 'Editor', size: 'full', onClose: () => undefined }), {});
    const full = document.querySelector('[role="dialog"]') as HTMLElement;
    // `phone:` is MEDIA.mobile: below 768 px, or a short touch screen (a phone sideways).
    expect(full.className).toContain('phone:max-w-none');
    expect(full.parentElement?.className).toContain('phone:p-0');
  });

  it('bare: the content is the whole panel, and still traps focus and closes on Escape', async () => {
    const onClose = vi.fn();
    mounted = await mount(
      () =>
        createElement(
          Dialog,
          { title: 'PDF preview', size: 'full', bare: true, onClose },
          createElement('a', { href: '#open' }, 'Open in new tab'),
          createElement('button', { type: 'button', onClick: onClose }, 'Close'),
        ),
      {}
    );
    const panel = document.querySelector('[role="dialog"]') as HTMLElement;
    expect(panel.getAttribute('aria-label')).toBe('PDF preview');
    expect(panel.querySelector('header, footer, [data-dialog-body], [data-action="close"]')).toBeNull();
    expect(panel.textContent).toBe('Open in new tabClose');

    const [link, button] = Array.from(panel.querySelectorAll<HTMLElement>('a, button'));
    button.focus();
    await act(async () => void press('Tab'));
    expect(document.activeElement).toBe(link);
    await act(async () => void press('Tab', { shiftKey: true }));
    expect(document.activeElement).toBe(button);
    await act(async () => void press('Escape'));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('flush: the body has no padding and lets its content scroll itself', async () => {
    mounted = await mount(
      () => createElement(Dialog, { title: 'Agents', flush: true, onClose: () => undefined }, createElement('ul', null)),
      {}
    );
    const body = document.querySelector('[data-dialog-body]') as HTMLElement;
    expect(body.className).toContain('flex-col');
    expect(body.className).not.toContain('px-5');
    expect(body.className).not.toContain('overflow-auto');
    expect(document.querySelector('header h2')?.textContent).toBe('Agents');
  });

  it('stays above the on-screen keyboard: the overlay ends where the visible viewport does', async () => {
    const viewport = Object.assign(new EventTarget(), { height: 500, offsetTop: 0 });
    vi.stubGlobal('visualViewport', viewport);
    vi.stubGlobal('innerHeight', 800);
    try {
      mounted = await mount(() => createElement(Dialog, { title: 'Rename', onClose: () => undefined }), {});
      const overlay = (document.querySelector('[role="dialog"]') as HTMLElement).parentElement as HTMLElement;
      expect(overlay.style.bottom).toBe('300px');
      await act(async () => {
        viewport.height = 800;
        viewport.dispatchEvent(new Event('resize'));
      });
      expect(overlay.style.bottom).toBe('0px');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('brings focus back inside when something outside took it', async () => {
    const outside = document.createElement('button');
    document.body.append(outside);
    mounted = await mount(
      () => createElement(Dialog, { title: 'Rename', onClose: () => undefined }, createElement('input', { 'aria-label': 'Name' })),
      {}
    );
    outside.focus();
    await act(async () => void press('Tab', {}, outside));
    expect(document.querySelector('[role="dialog"]')?.contains(document.activeElement)).toBe(true);
  });
});

describe('PromptDialog and ConfirmDialog', () => {
  it('name their field and submit once on ⌘/Ctrl+Enter', async () => {
    const onConfirm = vi.fn();
    mounted = await mount(
      () =>
        createElement(PromptDialog, {
          open: true,
          title: 'Sheet name',
          defaultValue: 'Sheet 1',
          onConfirm,
          onCancel: () => undefined,
        }),
      {}
    );
    const input = document.querySelector('[role="dialog"] input') as HTMLInputElement;
    expect(document.querySelector(`label[for="${input.id}"]`)?.textContent).toBe('Sheet name');
    await act(async () => void press('Enter', { ctrlKey: true }, input));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it('labels the type-to-confirm field and keeps the action off until it matches', async () => {
    const onConfirm = vi.fn();
    mounted = await mount(
      () =>
        createElement(ConfirmDialog, {
          open: true,
          title: 'Remove 3 individuals?',
          confirmText: '3',
          confirmLabel: 'Remove',
          onConfirm,
          onCancel: () => undefined,
        }),
      {}
    );
    const input = document.querySelector('[role="dialog"] input') as HTMLInputElement;
    expect(document.querySelector(`label[for="${input.id}"]`)?.textContent).toContain('to confirm');
    await act(async () => void press('Enter', { metaKey: true }, input));
    expect(onConfirm).not.toHaveBeenCalled();
    await mounted.type(input, '3');
    await act(async () => void press('Enter', { metaKey: true }, input));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});
