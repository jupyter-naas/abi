'use client';

/**
 * The List view: one line for each task, in groups (the Columns view's columns) that fold, a subtask
 * under its parent (`o` or the chevron folds and unfolds them). On a phone, the stages stand above
 * the list, each a way to its group. Rows have one height, and only the rows
 * in sight (and a few around them) are in the page: a list of 1,000 tasks scrolls as one of
 * 20. A row dragged onto another row or a group's header moves as in the Columns view.
 */
import { memo, useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react';
import { DndContext, DragOverlay, useDraggable, useDroppable, type DragEndEvent, type DragStartEvent } from '@dnd-kit/core';
import { ChevronDown, ChevronRight, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { dropMove, listWindow, type BoardColumn, type ListRow } from '@/lib/work/board-model';
import type { Task } from '@/lib/work/types';
import type { BoardViewProps } from './columns-view';
import { DRAG_ANNOUNCEMENTS, DROP_ANIMATION, boardCollisions, columnDropKey, parseDropId, taskKey, useCardSensors } from './drag';
import { TaskRowBody, useCardName, type CardInfo, type CardLook } from './task-card';

/** The height of each row and group header, in px (`--work-row` in board.css): on a phone, a row has two lines. */
export const LIST_ROW_PX = 40;
export const PHONE_ROW_PX = 64;
/** Rows kept in the page above and under the ones in sight. */
const OVERSCAN = 8;

export function ListView({
  columns,
  rows,
  focusSeq,
  open,
  phone = false,
  onFold,
  onFoldGroup,
  ...props
}: BoardViewProps & {
  columns: BoardColumn[];
  rows: ListRow[];
  /** Grows when a key selects a task: the list scrolls to it and focuses it. */
  focusSeq: number;
  /** The task open beside the list: its row comes in sight, once. */
  open: number | null;
  /** A phone's rows, and its strip of stages. */
  phone?: boolean;
  onFold: (taskId: number) => void;
  onFoldGroup: (key: string) => void;
}) {
  const rowPx = phone ? PHONE_ROW_PX : LIST_ROW_PX;
  const t = useTranslations('work.card');
  const { onMove, onRefuse, onLift, workflowOf, selected } = props;
  const sensors = useCardSensors();
  const scroller = useRef<HTMLDivElement>(null);
  const [view, setView] = useState({ top: 0, height: 800 });
  const [lifted, setLifted] = useState<Task | null>(null);

  useLayoutEffect(() => {
    const element = scroller.current;
    if (!element) return;
    const measure = () => setView({ top: element.scrollTop, height: element.clientHeight || 800 });
    measure();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    observer?.observe(element);
    return () => observer?.disconnect();
  }, []);

  const placeOf = (id: number | null) => (id === null ? -1 : rows.findIndex((row) => row.kind === 'task' && row.task.id === id));
  /** Bring the row at `index` in sight: only the rows in sight are in the page, so no row scrolls itself there. */
  const reveal = (element: HTMLDivElement, index: number) => {
    const top = index * rowPx;
    if (top < element.scrollTop) element.scrollTop = top;
    else if (top + rowPx > element.scrollTop + element.clientHeight) {
      element.scrollTop = top + rowPx - element.clientHeight;
    }
    setView({ top: element.scrollTop, height: element.clientHeight || 800 });
  };

  // A link may open any task of the list. Once, when it opens: the person scrolls and folds on from
  // there. A task that the list does not have yet (it was just made) is shown when its row comes.
  const revealed = useRef<number | null>(null);
  useEffect(() => {
    if (open === null) revealed.current = null;
    if (open === null || revealed.current === open) return;
    const at = placeOf(open);
    if (at < 0 && !columns.some((column) => column.tasks.some((task) => task.id === open))) return;
    revealed.current = open;
    if (scroller.current && at >= 0) reveal(scroller.current, at);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, rows]);

  // A key selected a task: bring its row in sight, then focus it.
  useEffect(() => {
    const element = scroller.current;
    const index = placeOf(selected);
    if (!element || index < 0 || focusSeq === 0) return;
    reveal(element, index);
    const frame = requestAnimationFrame(() =>
      element.querySelector<HTMLElement>(`[data-work-row][data-task-id="${selected}"]`)?.focus({ preventScroll: true }),
    );
    return () => cancelAnimationFrame(frame);
    // Only a new key press, not each new read of the rows.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusSeq]);

  const { start, end } = listWindow(rows.length, rowPx, view.top, view.height, OVERSCAN);
  const tasksById = new Map(columns.flatMap((column) => column.tasks.map((task) => [task.id, task] as const)));

  const { onNewTask } = props;
  const newTaskIn = (column: BoardColumn | undefined) =>
    onNewTask && column && props.takesNewTask(column) ? () => onNewTask(column) : null;

  const onDragStart = (event: DragStartEvent) => {
    const target = parseDropId(event.active.id);
    setLifted(target?.type === 'task' ? (tasksById.get(target.id) ?? null) : null);
    onLift(true);
  };

  const onDragEnd = (event: DragEndEvent) => {
    setLifted(null);
    onLift(false);
    const dragged = parseDropId(event.active.id);
    const over = parseDropId(event.over?.id);
    if (dragged?.type !== 'task' || !over) return;
    const task = tasksById.get(dragged.id);
    if (!task) return;
    const row = over.type === 'task' ? rows.find((r) => r.kind === 'task' && r.task.id === over.id) : undefined;
    const key = over.type === 'column' ? over.key : row?.kind === 'task' ? row.group : undefined;
    const column = columns.find((c) => c.key === key);
    if (!column) return;
    const move = dropMove(task, column, over.type === 'task' ? over.id : null, workflowOf(task));
    if (!move) return;
    if ('refused' in move) onRefuse(move.refused);
    else onMove(task, move.stage, move.before);
  };

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={boardCollisions}
      accessibility={{ announcements: DRAG_ANNOUNCEMENTS }}
      onDragStart={onDragStart}
      onDragEnd={onDragEnd}
      onDragCancel={() => {
        setLifted(null);
        onLift(false);
      }}
    >
      {phone && (
        <StageStrip
          rows={rows}
          at={Math.floor((view.top + 1) / rowPx)}
          onPick={(index) => scroller.current?.scrollTo({ top: index * rowPx })}
        />
      )}
      <div
        ref={scroller}
        className="work-list"
        style={{ '--work-row': `${rowPx}px` } as CSSProperties}
        data-phone={phone || undefined}
        data-card-lifted={lifted ? '' : undefined}
        data-testid="work-list"
        onScroll={(event) => setView({ top: event.currentTarget.scrollTop, height: event.currentTarget.clientHeight || 800 })}
      >
        <div className="work-list-space" style={{ height: rows.length * rowPx }}>
          <ul className="work-list-rows" style={{ transform: `translateY(${start * rowPx}px)` }} aria-label={t('tasks')}>
            {rows.slice(start, end).map((row) =>
              row.kind === 'group' ? (
                <GroupRow
                  key={`group:${row.key}`}
                  row={row}
                  onFold={onFoldGroup}
                  onNewTask={newTaskIn(columns.find((column) => column.key === row.key))}
                />
              ) : (
                <TaskRow
                  key={row.task.id}
                  row={row}
                  info={props.infoOf(row.task)}
                  look={props.look}
                  selected={selected === row.task.id}
                  movable={props.canMove(row.task)}
                  onSelect={props.onSelect}
                  onOpen={props.onOpen}
                  onFold={onFold}
                />
              ),
            )}
          </ul>
        </div>
      </div>
      <DragOverlay dropAnimation={DROP_ANIMATION}>
        {lifted ? (
          <div className="work-list-row work-list-overlay">
            <TaskRowBody info={props.infoOf(lifted)} look={props.look} depth={0} subtasks={0} folded={false} />
          </div>
        ) : null}
      </DragOverlay>
    </DndContext>
  );
}

/** A phone's stages in one line that scrolls, the one in sight marked; a tap goes to its group. */
function StageStrip({ rows, at, onPick }: { rows: ListRow[]; at: number; onPick: (index: number) => void }) {
  const t = useTranslations('work.card');
  const groups = rows.flatMap((row, index) => (row.kind === 'group' ? [{ ...row, index }] : []));
  const here = groups.filter((group) => group.index <= at).at(-1)?.key ?? groups[0]?.key;
  const strip = useRef<HTMLDivElement>(null);
  useEffect(() => {
    strip.current?.querySelector('[aria-current]')?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  }, [here]);
  return (
    <div ref={strip} className="work-stage-strip" role="group" aria-label={t('stages')}>
      {groups.map((group) => (
        <button key={group.key} type="button" aria-current={group.key === here ? 'true' : undefined} onClick={() => onPick(group.index)}>
          {group.label} <span>{group.count}</span>
        </button>
      ))}
    </div>
  );
}

function GroupRow({
  row,
  onFold,
  onNewTask,
}: {
  row: Extract<ListRow, { kind: 'group' }>;
  onFold: (key: string) => void;
  onNewTask: (() => void) | null;
}) {
  const t = useTranslations('work.card');
  const { setNodeRef, isOver } = useDroppable({ id: columnDropKey(row.key) });
  return (
    <li ref={setNodeRef} className={cn('work-list-group', isOver && 'work-list-over')} data-column={row.key}>
      <button type="button" className="work-list-group-name" aria-expanded={!row.folded} onClick={() => onFold(row.key)}>
        {row.folded ? <ChevronRight size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
        <span className="work-column-label">{row.label}</span>
        <span className="work-column-count">{row.count}</span>
      </button>
      {onNewTask && (
        <Button variant="ghost" size="icon" aria-label={t('newTaskIn', { column: row.label })} title={t('newTaskIn', { column: row.label })} onClick={onNewTask}>
          <Plus size={14} aria-hidden="true" />
        </Button>
      )}
    </li>
  );
}

const TaskRow = memo(function TaskRow({
  row,
  info,
  look,
  selected,
  movable,
  onSelect,
  onOpen,
  onFold,
}: {
  row: Extract<ListRow, { kind: 'task' }>;
  info: CardInfo;
  look: CardLook;
  selected: boolean;
  movable: boolean;
  onSelect: (taskId: number) => void;
  onOpen: (taskId: number) => void;
  onFold: (taskId: number) => void;
}) {
  const t = useTranslations('work.card');
  const id = taskKey(row.task.id);
  const drag = useDraggable({ id, disabled: !movable });
  const drop = useDroppable({ id });
  const ref = useCallback(
    (node: HTMLElement | null) => {
      drag.setNodeRef(node);
      drop.setNodeRef(node);
    },
    // The setters are stable for one id.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [id],
  );
  const select = useCallback(() => onSelect(row.task.id), [onSelect, row.task.id]);
  const name = useCardName(info, true);
  return (
    <li className="work-list-item">
      <div
        ref={ref}
        {...drag.attributes}
        {...drag.listeners}
        role="button"
        tabIndex={selected ? 0 : -1}
        aria-pressed={selected}
        aria-roledescription={movable ? t('draggable') : t('task')}
        aria-label={name}
        aria-expanded={row.children > 0 ? !row.folded : undefined}
        className={cn(
          'work-list-row',
          selected && 'work-list-selected',
          drag.isDragging && 'work-card-dragging',
          drop.isOver && !drag.isDragging && 'work-list-over',
        )}
        data-work-row=""
        data-task-id={row.task.id}
        data-depth={row.depth}
        onFocus={select}
        onClick={() => {
          select();
          onOpen(row.task.id);
        }}
      >
        <TaskRowBody info={info} look={look} depth={row.depth} subtasks={row.children} folded={row.folded} onFold={onFold} />
      </div>
    </li>
  );
});
