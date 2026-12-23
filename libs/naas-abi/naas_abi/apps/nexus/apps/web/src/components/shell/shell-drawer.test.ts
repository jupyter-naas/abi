// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { SHELL_OVERLAY, ShellDrawer } from './shell-drawer';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

async function open(onClose: () => void) {
  mounted = await mount(ShellDrawer, {
    side: 'start',
    label: 'Chat',
    onClose,
    children: createElement('a', { href: '/x' }, 'Item'),
  });
  return mounted;
}

const escape = () => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }));

describe('ShellDrawer', () => {
  it('shows its pane, named, on its side', async () => {
    const { host } = await open(vi.fn());
    const drawer = host.querySelector('[data-shell-drawer="start"]');
    expect(drawer?.getAttribute('aria-label')).toBe('Chat');
    expect(drawer?.textContent).toBe('Item');
  });

  it('marks its backdrop and its pane as the shell overlay', async () => {
    const { host } = await open(vi.fn());
    expect(host.querySelectorAll(SHELL_OVERLAY)).toHaveLength(2);
  });

  it('closes on a tap on the dimmed content', async () => {
    const onClose = vi.fn();
    const { host, click } = await open(onClose);
    await click(host.querySelector('button[aria-label="Close Chat"]'));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('closes on Escape', async () => {
    const onClose = vi.fn();
    await open(onClose);
    escape();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('leaves Escape to a dialog or a menu open over it, to a field, or to whoever used it', async () => {
    const onClose = vi.fn();
    await open(onClose);
    for (const [role, state] of [['dialog', 'open'], ['menu', null]]) {
      const layer = document.createElement('div');
      layer.setAttribute('role', role!);
      if (state) layer.setAttribute('data-state', state);
      document.body.append(layer);
      escape();
      layer.remove();
    }
    const field = document.createElement('textarea');
    document.body.append(field);
    field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    const used = new KeyboardEvent('keydown', { key: 'Escape', cancelable: true });
    used.preventDefault();
    window.dispatchEvent(used);
    expect(onClose).not.toHaveBeenCalled();
  });
});
