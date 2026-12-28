/**
 * The keys of the board, in the order the "?" dialog lists them. The page gives what each key
 * does (`BoardKeyActions`); a key with nothing to do in a view is not registered there, so the
 * dialog lists only the keys that act.
 */
import { msg, translate } from '@/i18n/message';
import type { Shortcut } from '@/lib/work/shortcuts';
import type { BoardView } from '@/lib/work/board-model';

export interface BoardKeyActions {
  /** Next (1) or previous (-1) task: in its column (Columns), in the list (List). */
  step: (delta: 1 | -1) => void;
  /** The column before (-1) or after (1): Columns only. */
  column: (delta: 1 | -1) => void;
  open: () => void;
  openFull: () => void;
  /** Null: the caller may make no task. */
  newTask: (() => void) | null;
  move: () => void;
  /** Up (-1) or down (1) in its column. */
  rank: (delta: 1 | -1) => void;
  search: () => void;
  toggleNeeds: () => void;
  toggleDone: () => void;
  nextView: () => void;
  archive: () => void;
  /** Fold or unfold the selected task's subtasks: List only. */
  fold: () => void;
  escape: () => void;
}

export function boardShortcuts(actions: BoardKeyActions, view: BoardView): Shortcut[] {
  const group = translate(msg('common.board'));
  const keys: Shortcut[] = [
    { keys: ['j', 'ArrowDown'], label: translate(msg('work.board.keys.nextTask')), group, run: () => actions.step(1) },
    { keys: ['k', 'ArrowUp'], label: translate(msg('work.board.keys.previousTask')), group, run: () => actions.step(-1) },
  ];
  if (view === 'columns') {
    keys.push(
      { keys: ['h', 'ArrowLeft'], label: translate(msg('work.board.keys.previousColumn')), group, run: () => actions.column(-1) },
      { keys: ['l', 'ArrowRight'], label: translate(msg('work.board.keys.nextColumn')), group, run: () => actions.column(1) },
    );
  }
  keys.push(
    { keys: ['Enter'], label: translate(msg('work.board.keys.openSide')), group, run: actions.open },
    { keys: ['Shift+Enter'], label: translate(msg('work.board.keys.openFull')), group, run: actions.openFull },
  );
  if (actions.newTask) keys.push({ keys: ['n'], label: translate(msg('work.board.keys.newTask')), group, run: actions.newTask });
  keys.push(
    { keys: ['m'], label: translate(msg('work.board.keys.moveTo')), group, run: actions.move },
    { keys: ['Alt+ArrowUp'], label: translate(msg('work.board.keys.up')), group, run: () => actions.rank(-1) },
    { keys: ['Alt+ArrowDown'], label: translate(msg('work.board.keys.down')), group, run: () => actions.rank(1) },
    { keys: ['a'], label: translate(msg('work.board.keys.archive')), group, run: actions.archive },
  );
  if (view === 'list') keys.push({ keys: ['o'], label: translate(msg('work.board.keys.fold')), group, run: actions.fold });
  keys.push(
    { keys: ['/'], label: translate(msg('common.search')), group, run: actions.search },
    { keys: ['f'], label: translate(msg('work.board.keys.needsYou')), group, run: actions.toggleNeeds },
    { keys: ['d'], label: translate(msg('work.board.keys.toggleDone')), group, run: actions.toggleDone },
    { keys: ['v'], label: translate(msg('work.board.keys.nextView')), group, run: actions.nextView },
    { keys: ['Escape'], label: translate(msg('work.board.keys.close')), group, run: actions.escape },
  );
  return keys;
}

/** The task after `delta` steps from `current` in `order` (the first or the last from none). */
export function stepIn(order: readonly number[], current: number | null, delta: 1 | -1): number | null {
  if (order.length === 0) return null;
  const at = current === null ? -1 : order.indexOf(current);
  if (at < 0) return delta === 1 ? order[0] : order[order.length - 1];
  return order[Math.min(order.length - 1, Math.max(0, at + delta))];
}

/**
 * The task in the column before or after `current`'s (`columns`: each column's task ids, in
 * order), at the same place or the last one there; the empty columns are passed over.
 */
export function stepColumn(columns: readonly (readonly number[])[], current: number | null, delta: 1 | -1): number | null {
  const filled = columns.filter((ids) => ids.length > 0);
  if (filled.length === 0) return null;
  const from = current === null ? -1 : filled.findIndex((ids) => ids.includes(current));
  if (from < 0) return filled[delta === 1 ? 0 : filled.length - 1][0];
  const to = filled[from + delta];
  if (!to) return current;
  const place = filled[from].indexOf(current as number);
  return to[Math.min(place, to.length - 1)];
}
