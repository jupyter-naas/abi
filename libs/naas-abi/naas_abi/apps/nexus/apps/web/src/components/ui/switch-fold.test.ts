// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { Fold } from './fold';
import { Switch } from './switch';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

const control = () => mounted!.host.querySelector<HTMLButtonElement>('[role="switch"]')!;

describe('Switch', () => {
  it('has a name and a state, and asks for the other state', async () => {
    const onChange = vi.fn();
    mounted = await mount(Switch, { label: 'Check the exports', checked: true, onChange });
    expect(control().getAttribute('aria-label')).toBe('Check the exports');
    expect(control().getAttribute('aria-checked')).toBe('true');
    expect(control().hasAttribute('aria-disabled')).toBe(false);
    await mounted.click(control());
    expect(onChange).toHaveBeenCalledExactlyOnceWith(false);
  });

  it('off limits: it changes nothing, keeps the focus, and says why', async () => {
    const onChange = vi.fn();
    mounted = await mount(Switch, { label: 'Check the exports', checked: false, disabled: true, reason: 'Its owner left.', onChange });
    await mounted.click(control());
    expect(onChange).not.toHaveBeenCalled();
    expect(control().getAttribute('aria-disabled')).toBe('true');
    control().focus();
    expect(document.activeElement).toBe(control());
    expect(control().title).toBe('Its owner left.');
    const described = document.getElementById(control().getAttribute('aria-describedby')!);
    expect(described?.textContent).toBe('Its owner left.');
  });

  it('a reason says nothing while the switch works', async () => {
    mounted = await mount(Switch, { label: 'Check the exports', checked: false, reason: 'Its owner left.', onChange: () => undefined });
    expect(control().title).toBe('');
    expect(mounted.host.textContent).toBe('');
  });
});

describe('Fold', () => {
  const line = () => mounted!.host.querySelector<HTMLButtonElement>('[aria-expanded]')!;

  it('opens and closes on its own, and holds its content only while it is open', async () => {
    mounted = await mount(Fold, { summary: 'The plan', children: 'The whole plan' });
    expect(line().getAttribute('aria-expanded')).toBe('false');
    expect(mounted.host.textContent).toBe('The plan');
    await mounted.click(line());
    expect(line().getAttribute('aria-expanded')).toBe('true');
    expect(mounted.host.textContent).toBe('The planThe whole plan');
    await mounted.click(line());
    expect(mounted.host.textContent).toBe('The plan');
  });

  it('follows the owner that gives `open`, and only asks it', async () => {
    const onOpenChange = vi.fn();
    mounted = await mount(Fold, { summary: 'Branch', children: 'The fields', open: true, onOpenChange });
    expect(mounted.host.textContent).toBe('BranchThe fields');
    await mounted.click(line());
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
    expect(line().getAttribute('aria-expanded')).toBe('true');
  });
});
