// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createShortcutRegistry } from '@/lib/work/shortcuts';
import { HELP_KEY } from '@/components/work/work-shortcuts';
import { boardShortcuts, stepColumn, stepIn, type BoardKeyActions } from './board-keys';

function actions(extra: Partial<BoardKeyActions> = {}): BoardKeyActions {
  return {
    step: vi.fn(),
    column: vi.fn(),
    open: vi.fn(),
    openFull: vi.fn(),
    newTask: vi.fn(),
    move: vi.fn(),
    rank: vi.fn(),
    search: vi.fn(),
    toggleNeeds: vi.fn(),
    toggleDone: vi.fn(),
    nextView: vi.fn(),
    archive: vi.fn(),
    fold: vi.fn(),
    escape: vi.fn(),
    ...extra,
  };
}

function press(key: string, init: KeyboardEventInit = {}, target: EventTarget = document.body): KeyboardEvent {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init });
  Object.defineProperty(event, 'target', { value: target });
  return event;
}

/** The registry as the Work section has it: the "?" key, then the board's keys. */
function registry(keys: BoardKeyActions, view: 'columns' | 'list') {
  const found = createShortcutRegistry();
  found.register([{ keys: [HELP_KEY], label: 'Keyboard shortcuts', run: vi.fn() }]);
  found.register(boardShortcuts(keys, view));
  return found;
}

afterEach(() => {
  document.body.innerHTML = '';
});

describe('the board keys', () => {
  it('register in each view with no key taken twice, and none the browser or Quick open uses', () => {
    for (const view of ['columns', 'list'] as const) {
      const keys = boardShortcuts(actions(), view).flatMap((s) => s.keys);
      expect(new Set(keys).size).toBe(keys.length);
      expect(keys.some((k) => /^Mod\+/.test(k))).toBe(false);
      expect(() => registry(actions(), view)).not.toThrow();
    }
  });

  it('do what each key says', () => {
    const keys = actions();
    const found = registry(keys, 'columns');
    const cases: [string, KeyboardEventInit, () => void][] = [
      ['j', {}, () => expect(keys.step).toHaveBeenLastCalledWith(1)],
      ['ArrowUp', {}, () => expect(keys.step).toHaveBeenLastCalledWith(-1)],
      ['l', {}, () => expect(keys.column).toHaveBeenLastCalledWith(1)],
      ['ArrowLeft', {}, () => expect(keys.column).toHaveBeenLastCalledWith(-1)],
      ['Enter', {}, () => expect(keys.open).toHaveBeenCalledOnce()],
      ['Enter', { shiftKey: true }, () => expect(keys.openFull).toHaveBeenCalledOnce()],
      ['n', {}, () => expect(keys.newTask).toHaveBeenCalledOnce()],
      ['m', {}, () => expect(keys.move).toHaveBeenCalledOnce()],
      ['ArrowUp', { altKey: true }, () => expect(keys.rank).toHaveBeenLastCalledWith(-1)],
      ['ArrowDown', { altKey: true }, () => expect(keys.rank).toHaveBeenLastCalledWith(1)],
      ['a', {}, () => expect(keys.archive).toHaveBeenCalledOnce()],
      ['/', {}, () => expect(keys.search).toHaveBeenCalledOnce()],
      ['f', {}, () => expect(keys.toggleNeeds).toHaveBeenCalledOnce()],
      ['d', {}, () => expect(keys.toggleDone).toHaveBeenCalledOnce()],
      ['v', {}, () => expect(keys.nextView).toHaveBeenCalledOnce()],
      ['Escape', {}, () => expect(keys.escape).toHaveBeenCalledOnce()],
    ];
    for (const [key, init, check] of cases) {
      expect(found.handle(press(key, init))).toBe(true);
      check();
    }
    // Alt+↑ ranks; it does not step.
    expect(keys.step).toHaveBeenCalledTimes(2);
  });

  it('give the column keys to Columns and the fold key to List only', () => {
    const keys = actions();
    expect(registry(keys, 'list').handle(press('h'))).toBe(false);
    expect(registry(keys, 'columns').handle(press('o'))).toBe(false);
    expect(registry(keys, 'list').handle(press('o'))).toBe(true);
    expect(keys.fold).toHaveBeenCalledOnce();
  });

  it('give no New task key to a person who may make no task', () => {
    const keys = actions({ newTask: null });
    expect(boardShortcuts(keys, 'columns').some((s) => s.keys.includes('n'))).toBe(false);
    expect(registry(keys, 'columns').handle(press('n'))).toBe(false);
  });

  it('do nothing in a field or while a dialog is open', () => {
    const keys = actions();
    const found = registry(keys, 'columns');
    const input = document.createElement('input');
    document.body.appendChild(input);
    expect(found.handle(press('m', {}, input))).toBe(false);
    const dialog = document.createElement('div');
    dialog.setAttribute('role', 'dialog');
    document.body.appendChild(dialog);
    expect(found.handle(press('m'))).toBe(false);
    expect(keys.move).not.toHaveBeenCalled();
  });
});

describe('stepping', () => {
  it('goes to the next or previous task, and starts from an end', () => {
    expect(stepIn([1, 2, 3], 2, 1)).toBe(3);
    expect(stepIn([1, 2, 3], 3, 1)).toBe(3);
    expect(stepIn([1, 2, 3], 1, -1)).toBe(1);
    expect(stepIn([1, 2, 3], null, 1)).toBe(1);
    expect(stepIn([1, 2, 3], 9, -1)).toBe(3);
    expect(stepIn([], 1, 1)).toBeNull();
  });

  it('goes to the next column with tasks, at the same place or its last task', () => {
    const columns = [[1, 2, 3], [], [4]];
    expect(stepColumn(columns, 3, 1)).toBe(4);
    expect(stepColumn(columns, 4, -1)).toBe(1);
    expect(stepColumn(columns, 4, 1)).toBe(4);
    expect(stepColumn(columns, null, -1)).toBe(4);
    expect(stepColumn([[], []], null, 1)).toBeNull();
  });
});
