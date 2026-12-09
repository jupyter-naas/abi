// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  createShortcutRegistry,
  isMacPlatform,
  isReservedKey,
  isTypingTarget,
  keyLabel,
  keyMatches,
  overlayOpen,
  parseKey,
} from './shortcuts';
import { shortcutGroups } from '@/components/work/work-shortcuts';

function press(key: string, init: KeyboardEventInit = {}, target: EventTarget = document.body): KeyboardEvent {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init });
  Object.defineProperty(event, 'target', { value: target });
  return event;
}

function element(html: string): HTMLElement {
  const holder = document.createElement('div');
  holder.innerHTML = html;
  document.body.appendChild(holder);
  return holder.firstElementChild as HTMLElement;
}

afterEach(() => {
  document.body.innerHTML = '';
});

describe('parseKey and keyMatches', () => {
  it('reads the modifiers and a lower-case letter', () => {
    expect(parseKey('Mod+Shift+K')).toEqual({ key: 'k', shift: true, alt: false, mod: true });
    expect(parseKey('+')).toEqual({ key: '+', shift: false, alt: false, mod: false });
    expect(parseKey('Shift++')).toEqual({ key: '+', shift: true, alt: false, mod: false });
    expect(() => parseKey('Hyper+k')).toThrow();
  });

  it('matches ⌘ and Ctrl as Mod, and a capital as Shift', () => {
    expect(keyMatches(parseKey('Mod+s'), press('s', { metaKey: true }))).toBe(true);
    expect(keyMatches(parseKey('Mod+s'), press('s', { ctrlKey: true }))).toBe(true);
    expect(keyMatches(parseKey('s'), press('s', { ctrlKey: true }))).toBe(false);
    expect(keyMatches(parseKey('Shift+n'), press('N', { shiftKey: true }))).toBe(true);
    expect(keyMatches(parseKey('n'), press('N', { shiftKey: true }))).toBe(false);
  });

  it('matches a symbol whatever Shift typed it', () => {
    expect(keyMatches(parseKey('?'), press('?', { shiftKey: true }))).toBe(true);
    expect(keyMatches(parseKey('/'), press('/'))).toBe(true);
  });
});

describe('isTypingTarget and overlayOpen', () => {
  it('knows the fields', () => {
    expect(isTypingTarget(element('<input />'))).toBe(true);
    expect(isTypingTarget(element('<textarea></textarea>'))).toBe(true);
    expect(isTypingTarget(element('<select></select>'))).toBe(true);
    expect(isTypingTarget(element('<div contenteditable="true"></div>'))).toBe(true);
    expect(isTypingTarget(element('<div contenteditable=""></div>'))).toBe(true);
    expect(isTypingTarget(element('<button>x</button>'))).toBe(false);
    expect(isTypingTarget(null)).toBe(false);
  });

  it('knows an open dialog or menu', () => {
    expect(overlayOpen(document)).toBe(false);
    element('<div role="dialog"></div>');
    expect(overlayOpen(document)).toBe(true);
  });
});

describe('the registry', () => {
  it('runs the shortcut of a key and prevents its default', () => {
    const registry = createShortcutRegistry();
    const run = vi.fn();
    registry.register([{ keys: ['j', 'ArrowDown'], label: 'Next', run }]);
    const event = press('ArrowDown');
    expect(registry.handle(event)).toBe(true);
    expect(run).toHaveBeenCalledWith(event);
    expect(event.defaultPrevented).toBe(true);
    expect(registry.handle(press('k'))).toBe(false);
  });

  it('fires no key in an input, a textarea, a select or a contenteditable', () => {
    const registry = createShortcutRegistry();
    const run = vi.fn();
    registry.register([{ keys: ['j'], label: 'Next', run }]);
    for (const html of ['<input />', '<textarea></textarea>', '<select></select>', '<div contenteditable="true"></div>']) {
      const event = press('j', {}, element(html));
      expect(registry.handle(event)).toBe(false);
      expect(event.defaultPrevented).toBe(false);
    }
    expect(run).not.toHaveBeenCalled();
  });

  it('lets a ⌘/Ctrl shortcut that says so act in a field', () => {
    const registry = createShortcutRegistry();
    const save = vi.fn();
    registry.register([{ keys: ['Mod+s'], label: 'Save', run: save, inFields: true }]);
    expect(registry.handle(press('s', { ctrlKey: true }, element('<textarea></textarea>')))).toBe(true);
    expect(save).toHaveBeenCalledOnce();
    expect(() => registry.register([{ keys: ['x'], label: 'Bad', run: vi.fn(), inFields: true }])).toThrow();
  });

  it('fires no key while a dialog or a menu is open', () => {
    const registry = createShortcutRegistry();
    const run = vi.fn();
    registry.register([{ keys: ['j'], label: 'Next', run }]);
    for (const role of ['dialog', 'alertdialog', 'menu', 'listbox']) {
      const overlay = element(`<div role="${role}"></div>`);
      expect(registry.handle(press('j'))).toBe(false);
      overlay.remove();
    }
    expect(run).not.toHaveBeenCalled();
    expect(registry.handle(press('j'))).toBe(true);
  });

  it('never takes ⌘P / Ctrl+P', () => {
    const registry = createShortcutRegistry();
    expect(() => registry.register([{ keys: ['Mod+p'], label: 'Print', run: vi.fn() }])).toThrow(/Quick open/);
    expect(() => registry.register([{ keys: ['Mod+P'], label: 'Print', run: vi.fn() }])).toThrow(/Quick open/);
    const run = vi.fn();
    registry.register([{ keys: ['p'], label: 'Plain p', run }]);
    for (const init of [{ metaKey: true }, { ctrlKey: true }]) {
      const event = press('p', init);
      expect(isReservedKey(event)).toBe(true);
      expect(registry.handle(event)).toBe(false);
      expect(event.defaultPrevented).toBe(false);
    }
    expect(run).not.toHaveBeenCalled();
  });

  it('leaves a combination no shortcut names to the browser', () => {
    const registry = createShortcutRegistry();
    registry.register([{ keys: ['r'], label: 'Rename', run: vi.fn() }]);
    const event = press('r', { metaKey: true });
    expect(registry.handle(event)).toBe(false);
    expect(event.defaultPrevented).toBe(false);
  });

  it('skips an event already handled or typed in a composition', () => {
    const registry = createShortcutRegistry();
    const run = vi.fn();
    registry.register([{ keys: ['j'], label: 'Next', run }]);
    const handled = press('j');
    handled.preventDefault();
    expect(registry.handle(handled)).toBe(false);
    expect(registry.handle(press('j', { isComposing: true }))).toBe(false);
    expect(run).not.toHaveBeenCalled();
  });

  it('leaves a key to the browser when its shortcut says it does not act there', () => {
    const registry = createShortcutRegistry();
    const run = vi.fn();
    registry.register([{ keys: ['Enter'], label: 'Edit', run, when: (event) => event.target === document.body }]);
    const onButton = press('Enter', {}, element('<button>Add</button>'));
    expect(registry.handle(onButton)).toBe(false);
    expect(onButton.defaultPrevented).toBe(false);
    expect(registry.handle(press('Enter'))).toBe(true);
    expect(run).toHaveBeenCalledOnce();
  });

  it('refuses a key taken twice, and frees it on removal', () => {
    const registry = createShortcutRegistry();
    const remove = registry.register([{ keys: ['n'], label: 'New', run: vi.fn() }]);
    expect(() => registry.register([{ keys: ['n'], label: 'Other', run: vi.fn() }])).toThrow(/New/);
    const listener = vi.fn();
    registry.subscribe(listener);
    remove();
    expect(listener).toHaveBeenCalledOnce();
    expect(registry.list()).toEqual([]);
    expect(() => registry.register([{ keys: ['n'], label: 'Other', run: vi.fn() }])).not.toThrow();
  });

  it("lets a layer's key act in place of the page's while it is registered", () => {
    const registry = createShortcutRegistry();
    const page = vi.fn();
    const panel = vi.fn();
    registry.register([
      { keys: ['m'], label: 'Move the card', run: page },
      { keys: ['j', 'ArrowDown'], label: 'Next card', run: vi.fn() },
    ]);
    const remove = registry.register([{ keys: ['m'], label: 'Move the task', run: panel }], { over: true });
    registry.handle(press('m'));
    expect(panel).toHaveBeenCalledOnce();
    expect(page).not.toHaveBeenCalled();
    // "?" lists the key that acts, once.
    expect(registry.list().map((s) => s.label)).toEqual(['Next card', 'Move the task']);
    // The page may register its key again meanwhile (a new render); two layers may not.
    expect(() => registry.register([{ keys: ['m'], label: 'Move again', run: vi.fn() }])).toThrow(/Move the card/);
    expect(() => registry.register([{ keys: ['m'], label: 'Other layer', run: vi.fn() }], { over: true })).toThrow(/Move the task/);
    remove();
    registry.handle(press('m'));
    expect(page).toHaveBeenCalledOnce();
    expect(registry.list().map((s) => s.label)).toEqual(['Move the card', 'Next card']);
  });

  it("keeps a layer's key out of fields too", () => {
    const registry = createShortcutRegistry();
    const panel = vi.fn();
    registry.register([{ keys: ['e'], label: 'Edit', run: panel }], { over: true });
    expect(registry.handle(press('e', {}, element('<textarea></textarea>')))).toBe(false);
    expect(panel).not.toHaveBeenCalled();
  });
});

describe('the "?" dialog', () => {
  it('shows the keys for the platform', () => {
    expect(keyLabel('Mod+s', true)).toEqual(['⌘', 'S']);
    expect(keyLabel('Mod+s', false)).toEqual(['Ctrl', 'S']);
    expect(keyLabel('Shift+n', false)).toEqual(['Shift', 'N']);
    expect(keyLabel('ArrowDown', false)).toEqual(['↓']);
    expect(keyLabel('j', false)).toEqual(['j']);
    expect(isMacPlatform({ platform: 'MacIntel' })).toBe(true);
    expect(isMacPlatform({ platform: 'Linux x86_64', userAgent: 'X11' })).toBe(false);
  });

  it('groups the keys, "?" last', () => {
    const run = vi.fn();
    const groups = shortcutGroups([
      { keys: ['?'], label: 'Keyboard shortcuts', run },
      { keys: ['j'], label: 'Next', group: 'Board', run },
      { keys: ['x'], label: 'Loose', run },
      { keys: ['n'], label: 'New project', group: 'Projects', run },
      { keys: ['k'], label: 'Previous', group: 'Board', run },
    ]);
    expect(groups.map((g) => [g.label, g.items.map((s) => s.label)])).toEqual([
      ['Board', ['Next', 'Previous']],
      ['Projects', ['New project']],
      ['', ['Loose', 'Keyboard shortcuts']],
    ]);
  });
});
