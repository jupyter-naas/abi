/**
 * The workflow editor's keys, for the Work registry (`shortcuts.ts`). Each key does an action
 * that the side sheet also does.
 *
 * - in the graph, ← → ↑ ↓ select a stage or a link (`arrowSelection`); in the list, ↑ ↓ and `j` `k`
 *   select a stage; Enter: edit it in the sheet;
 * - Alt+← / Alt+→ in the graph, Alt+↑ / Alt+↓ in the list: move the selected stage; `c`: connect it;
 * - Delete (or Backspace): remove the selected element; ⌘S / Ctrl+S: save, also in a field;
 * - Esc: close the sheet.
 *
 * The keys of a view act only when the focus is on it or on nothing (`onCanvas`): on a focused
 * button of the sheet, Enter stays the button's. A read-only editor keeps the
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

/** The two ways to see the workflow: the list of its stages, and its graph. */
export type EditorView = 'stages' | 'graph';

/**
 * The keys of a view. In the graph an arrow goes to the stage beside, up and down through the links
 * of the stage; in the list, up and down (`j`, `k`) go through the stages. The others act in both.
 */
export function workflowEditorShortcuts(actions: WorkflowEditorActions, editable: boolean, view: EditorView = 'graph'): Shortcut[] {
  const group = translate(KEY_GROUP);
  const here = { group, when: onCanvas };
  const list = view === 'stages';
  const before = translate(msg('work.editor.keys.stageBefore'));
  const after = translate(msg('work.editor.keys.stageAfter'));
  const keys: Shortcut[] = list
    ? [
        { keys: ['ArrowUp', 'k'], label: before, ...here, run: () => actions.select('ArrowLeft') },
        { keys: ['ArrowDown', 'j'], label: after, ...here, run: () => actions.select('ArrowRight') },
      ]
    : [
        { keys: ['ArrowLeft'], label: before, ...here, run: () => actions.select('ArrowLeft') },
        { keys: ['ArrowRight'], label: after, ...here, run: () => actions.select('ArrowRight') },
        { keys: ['ArrowDown'], label: translate(msg('work.editor.keys.nextLink')), ...here, run: () => actions.select('ArrowDown') },
        { keys: ['ArrowUp'], label: translate(msg('work.editor.keys.linkBefore')), ...here, run: () => actions.select('ArrowUp') },
      ];
  keys.push({ keys: ['Enter'], label: translate(msg('work.editor.keys.edit')), ...here, run: () => actions.edit() });
  if (editable) {
    const earlier = { label: translate(msg('work.editor.keys.moveEarlier')), ...here, run: () => actions.move(-1) };
    const later = { label: translate(msg('work.editor.keys.moveLater')), ...here, run: () => actions.move(1) };
    if (list) keys.push({ ...earlier, keys: ['Alt+ArrowUp'] }, { ...later, keys: ['Alt+ArrowDown'] });
    else keys.push({ ...earlier, keys: ['Alt+ArrowLeft'] }, { ...later, keys: ['Alt+ArrowRight'] });
    keys.push(
      { keys: ['c'], label: translate(msg('work.editor.keys.connect')), ...here, run: () => actions.connect() },
      { keys: ['Delete', 'Backspace'], label: translate(msg('work.editor.keys.remove')), ...here, run: () => actions.remove() },
      { keys: ['Mod+s'], label: translate(msg('common.save')), group, inFields: true, run: () => actions.save() },
    );
  }
  keys.push({ keys: ['Escape'], label: translate(msg('work.editor.keys.close')), group, run: () => actions.close() });
  return keys;
}
