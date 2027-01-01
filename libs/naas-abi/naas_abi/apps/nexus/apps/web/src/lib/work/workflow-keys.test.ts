// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createShortcutRegistry } from './shortcuts';
import { CANVAS_ATTRIBUTE, onCanvas, workflowEditorShortcuts, type EditorView, type WorkflowEditorActions } from './workflow-keys';

function actions(): { [K in keyof WorkflowEditorActions]: ReturnType<typeof vi.fn> } {
  return {
    select: vi.fn(),
    edit: vi.fn(),
    move: vi.fn(),
    connect: vi.fn(),
    remove: vi.fn(),
    save: vi.fn(),
    close: vi.fn(),
  };
}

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

function editor(editable = true, view: EditorView = 'graph') {
  const done = actions();
  const registry = createShortcutRegistry();
  registry.register(workflowEditorShortcuts(done as unknown as WorkflowEditorActions, editable, view));
  return { done, registry };
}

afterEach(() => {
  document.body.innerHTML = '';
});

describe('the workflow editor keys', () => {
  it('select with the arrows, edit with Enter, close with Esc', () => {
    const { done, registry } = editor();
    for (const arrow of ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown']) {
      expect(registry.handle(press(arrow))).toBe(true);
      expect(done.select).toHaveBeenLastCalledWith(arrow);
    }
    expect(registry.handle(press('Enter'))).toBe(true);
    expect(done.edit).toHaveBeenCalledOnce();
    expect(registry.handle(press('Escape'))).toBe(true);
    expect(done.close).toHaveBeenCalledOnce();
  });

  it('move a column with Alt and an arrow, connect with c, remove with Delete or Backspace', () => {
    const { done, registry } = editor();
    registry.handle(press('ArrowLeft', { altKey: true }));
    registry.handle(press('ArrowRight', { altKey: true }));
    expect(done.move.mock.calls).toEqual([[-1], [1]]);
    expect(done.select).not.toHaveBeenCalled();
    registry.handle(press('c'));
    expect(done.connect).toHaveBeenCalledOnce();
    registry.handle(press('Delete'));
    registry.handle(press('Backspace'));
    expect(done.remove).toHaveBeenCalledTimes(2);
  });

  it('go up and down through the stages of the list, also with j and k, and move one with Alt', () => {
    const { done, registry } = editor(true, 'stages');
    for (const key of ['ArrowUp', 'k']) {
      expect(registry.handle(press(key))).toBe(true);
      expect(done.select).toHaveBeenLastCalledWith('ArrowLeft');
    }
    for (const key of ['ArrowDown', 'j']) {
      expect(registry.handle(press(key))).toBe(true);
      expect(done.select).toHaveBeenLastCalledWith('ArrowRight');
    }
    registry.handle(press('ArrowUp', { altKey: true }));
    registry.handle(press('ArrowDown', { altKey: true }));
    expect(done.move.mock.calls).toEqual([[-1], [1]]);
    for (const key of ['c', 'Delete', 'Enter', 'Escape']) expect(registry.handle(press(key))).toBe(true);
    for (const act of [done.connect, done.remove, done.edit, done.close]) expect(act).toHaveBeenCalledOnce();
    // The arrows of the page stay the browser's.
    expect(registry.handle(press('ArrowRight'))).toBe(false);
  });

  it('save with ⌘S or Ctrl+S, also while the focus is in a field', () => {
    const { done, registry } = editor();
    const inField = press('s', { ctrlKey: true }, element('<input />'));
    expect(registry.handle(inField)).toBe(true);
    expect(inField.defaultPrevented).toBe(true);
    registry.handle(press('s', { metaKey: true }));
    expect(done.save).toHaveBeenCalledTimes(2);
  });

  it('take no other key while the focus is in a field', () => {
    const { done, registry } = editor();
    const field = element('<textarea></textarea>');
    for (const key of ['ArrowLeft', 'Enter', 'c', 'Delete', 'Backspace']) {
      const event = press(key, {}, field);
      expect(registry.handle(event)).toBe(false);
      expect(event.defaultPrevented).toBe(false);
    }
    expect(Object.values(done).every((fn) => fn.mock.calls.length === 0)).toBe(true);
  });

  it('leave Enter and Delete to a focused button of the panel, and act on the canvas', () => {
    const { done, registry } = editor();
    const button = element('<button>Add agent</button>');
    const enter = press('Enter', {}, button);
    expect(registry.handle(enter)).toBe(false);
    expect(enter.defaultPrevented).toBe(false);
    const node = element(`<div ${CANVAS_ATTRIBUTE}><div tabindex="0" class="node">Build</div></div>`).firstElementChild!;
    expect(onCanvas({ target: node })).toBe(true);
    expect(registry.handle(press('Enter', {}, node))).toBe(true);
    expect(done.edit).toHaveBeenCalledOnce();
  });

  it('never take ⌘P / Ctrl+P', () => {
    const { registry } = editor();
    const event = press('p', { metaKey: true });
    expect(registry.handle(event)).toBe(false);
    expect(event.defaultPrevented).toBe(false);
  });

  it('keep only the keys that select and close in a read-only editor', () => {
    const { done, registry } = editor(false);
    for (const [key, init] of [['c', {}], ['Delete', {}], ['ArrowLeft', { altKey: true }], ['s', { ctrlKey: true }]] as const) {
      const event = press(key, init);
      expect(registry.handle(event)).toBe(false);
      expect(event.defaultPrevented).toBe(false);
    }
    expect(registry.handle(press('ArrowRight'))).toBe(true);
    expect(done.select).toHaveBeenCalledWith('ArrowRight');
    expect(done.move).not.toHaveBeenCalled();
    expect(done.save).not.toHaveBeenCalled();
  });
});
