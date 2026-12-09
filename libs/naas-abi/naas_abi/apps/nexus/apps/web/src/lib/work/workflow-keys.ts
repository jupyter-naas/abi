/**
 * The workflow editor's keys, for the Work registry (`shortcuts.ts`). Each key does an action
 * that the side panel also does.
 *
 * - ← → ↑ ↓: select a column or an edge (`arrowSelection`); Enter: edit it in the panel;
 * - Alt+← / Alt+→: move the selected column; `c`: connect it to another column;
 * - Delete (or Backspace): remove the selected element; ⌘S / Ctrl+S: save, also in a field;
 * - Esc: close the panel.
 *
 * The keys of the graph act only when the focus is on the canvas or on nothing (`onCanvas`):
 * on a focused button of the panel, Enter stays the button's. A read-only editor keeps the
 * keys that select and the one that closes the panel.
 */
import type { Shortcut } from './shortcuts';
import type { Arrow } from './workflow-graph';

export const CANVAS_ATTRIBUTE = 'data-workflow-canvas';
export const KEY_GROUP = 'Workflow editor';

export interface WorkflowEditorActions {
  select: (arrow: Arrow) => void;
  edit: () => void;
  move: (by: -1 | 1) => void;
  connect: () => void;
  remove: () => void;
  save: () => void;
  close: () => void;
}

/** Whether the event's focus is the canvas (or an element on it), or no element. */
export function onCanvas(event: Pick<KeyboardEvent, 'target'>): boolean {
  const target = event.target as Element | null;
  if (!target || typeof target !== 'object' || !('tagName' in target)) return true;
  const tag = String(target.tagName).toUpperCase();
  if (tag === 'BODY' || tag === 'HTML') return true;
  return Boolean(target.closest?.(`[${CANVAS_ATTRIBUTE}]`));
}

export function workflowEditorShortcuts(actions: WorkflowEditorActions, editable: boolean): Shortcut[] {
  const group = KEY_GROUP;
  const keys: Shortcut[] = [
    { keys: ['ArrowLeft'], label: 'Column before', group, when: onCanvas, run: () => actions.select('ArrowLeft') },
    { keys: ['ArrowRight'], label: 'Column after', group, when: onCanvas, run: () => actions.select('ArrowRight') },
    { keys: ['ArrowDown'], label: 'Next edge of the column', group, when: onCanvas, run: () => actions.select('ArrowDown') },
    { keys: ['ArrowUp'], label: 'Edge before, then the column', group, when: onCanvas, run: () => actions.select('ArrowUp') },
    { keys: ['Enter'], label: 'Edit the selection', group, when: onCanvas, run: () => actions.edit() },
  ];
  if (editable) {
    keys.push(
      { keys: ['Alt+ArrowLeft'], label: 'Move the column left', group, when: onCanvas, run: () => actions.move(-1) },
      { keys: ['Alt+ArrowRight'], label: 'Move the column right', group, when: onCanvas, run: () => actions.move(1) },
      { keys: ['c'], label: 'Connect the column', group, when: onCanvas, run: () => actions.connect() },
      { keys: ['Delete', 'Backspace'], label: 'Remove the selection', group, when: onCanvas, run: () => actions.remove() },
      { keys: ['Mod+s'], label: 'Save', group, inFields: true, run: () => actions.save() },
    );
  }
  keys.push({ keys: ['Escape'], label: 'Close the panel', group, run: () => actions.close() });
  return keys;
}
