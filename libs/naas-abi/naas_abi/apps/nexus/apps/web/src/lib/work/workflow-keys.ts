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
import { msg, translate } from '@/i18n/message';
import type { Shortcut } from './shortcuts';
import type { Arrow } from './workflow-graph';

export const CANVAS_ATTRIBUTE = 'data-workflow-canvas';
export const KEY_GROUP = msg('work.editor.keys.group');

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
  const group = translate(KEY_GROUP);
  const keys: Shortcut[] = [
    { keys: ['ArrowLeft'], label: translate(msg('work.editor.keys.columnBefore')), group, when: onCanvas, run: () => actions.select('ArrowLeft') },
    { keys: ['ArrowRight'], label: translate(msg('work.editor.keys.columnAfter')), group, when: onCanvas, run: () => actions.select('ArrowRight') },
    { keys: ['ArrowDown'], label: translate(msg('work.editor.keys.nextEdge')), group, when: onCanvas, run: () => actions.select('ArrowDown') },
    { keys: ['ArrowUp'], label: translate(msg('work.editor.keys.edgeBefore')), group, when: onCanvas, run: () => actions.select('ArrowUp') },
    { keys: ['Enter'], label: translate(msg('work.editor.keys.edit')), group, when: onCanvas, run: () => actions.edit() },
  ];
  if (editable) {
    keys.push(
      { keys: ['Alt+ArrowLeft'], label: translate(msg('work.editor.keys.moveLeft')), group, when: onCanvas, run: () => actions.move(-1) },
      { keys: ['Alt+ArrowRight'], label: translate(msg('work.editor.keys.moveRight')), group, when: onCanvas, run: () => actions.move(1) },
      { keys: ['c'], label: translate(msg('work.editor.keys.connect')), group, when: onCanvas, run: () => actions.connect() },
      { keys: ['Delete', 'Backspace'], label: translate(msg('work.editor.keys.remove')), group, when: onCanvas, run: () => actions.remove() },
      { keys: ['Mod+s'], label: translate(msg('common.save')), group, inFields: true, run: () => actions.save() },
    );
  }
  keys.push({ keys: ['Escape'], label: translate(msg('work.editor.keys.close')), group, run: () => actions.close() });
  return keys;
}
