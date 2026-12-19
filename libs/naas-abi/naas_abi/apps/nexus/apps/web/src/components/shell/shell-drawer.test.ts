// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { ShellDrawer } from './shell-drawer';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

async function open(onClose: () => void) {
  mounted = await mount(ShellDrawer, {
    side: 'left',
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
    const drawer = host.querySelector('[data-shell-drawer="left"]');
    expect(drawer?.getAttribute('aria-label')).toBe('Chat');
    expect(drawer?.textContent).toBe('Item');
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

  it('leaves Escape to a dialog open over it, or to a field that used it', async () => {
    const onClose = vi.fn();
    await open(onClose);
    const dialog = document.createElement('div');
    dialog.setAttribute('role', 'dialog');
    dialog.setAttribute('aria-modal', 'true');
    document.body.append(dialog);
    escape();
    dialog.remove();
    const used = new KeyboardEvent('keydown', { key: 'Escape', cancelable: true });
    used.preventDefault();
    window.dispatchEvent(used);
    expect(onClose).not.toHaveBeenCalled();
  });
});
