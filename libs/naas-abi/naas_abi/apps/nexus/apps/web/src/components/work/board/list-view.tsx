'use client';

/**
 * The List view: rows grouped by column (the Columns view's columns), a subtask under its
 * parent (`o` or the chevron folds and unfolds them). Rows have one height, and only the rows
 * in sight (and a few around them) are in the page: a list of 1,000 tasks scrolls as one of
 * 20. A row dragged onto another row or a group's header moves as in the Columns view.
 */
import { memo, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { DndContext, DragOverlay, useDraggable, useDroppable, type DragEndEvent, type DragStartEvent } from '@dnd-kit/core';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { dropMove, listWindow, type BoardColumn, type ListRow } from '@/lib/work/board-model';
import type { Task } from '@/lib/work/types';
import type { BoardViewProps } from './columns-view';
import { DRAG_ANNOUNCEMENTS, DROP_ANIMATION, boardCollisions, columnDropKey, parseDropId, taskKey, useCardSensors } from './drag';
import { TaskRowBody, type CardInfo } from './task-card';

/** The height of each row and group header, in px (`.work-list-row` in board.css). */
export const LIST_ROW_PX = 40;
/** Rows kept in the page above and under the ones in sight. */
const OVERSCAN = 8;

export function ListView({
  columns,
  rows,
  focusSeq,
  onFold,
  ...props
}: BoardViewProps & {
  columns: BoardColumn[];
  rows: ListRow[];
  /** Grows when a key selects a task: the list scrolls to it and focuses it. */
  focusSeq: number;
  onFold: (taskId: number) => void;
}) {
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

  // A key selected a task: bring its row in sight, then focus it.
  useEffect(() => {
    const element = scroller.current;
    if (!element || selected === null || focusSeq === 0) return;
    const index = rows.findIndex((row) => row.kind === 'task' && row.task.id === selected);
    if (index < 0) return;
    const top = index * LIST_ROW_PX;
    if (top < element.scrollTop) element.scrollTop = top;
    else if (top + LIST_ROW_PX > element.scrollTop + element.clientHeight) {
      element.scrollTop = top + LIST_ROW_PX - element.clientHeight;
    }
    setView({ top: element.scrollTop, height: element.clientHeight || 800 });
    const frame = requestAnimationFrame(() =>
      element.querySelector<HTMLElement>(`[data-work-row][data-task-id="${selected}"]`)?.focus({ preventScroll: true }),
    );
    return () => cancelAnimationFrame(frame);
    // Only a new key press, not each new read of the rows.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusSeq]);

  const { start, end } = listWindow(rows.length, LIST_ROW_PX, view.top, view.height, OVERSCAN);
  const tasksById = new Map(columns.flatMap((column) => column.tasks.map((task) => [task.id, task] as const)));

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
      <div
        ref={scroller}
        className="work-list"
        data-card-lifted={lifted ? '' : undefined}
        data-testid="work-list"
        onScroll={(event) => setView({ top: event.currentTarget.scrollTop, height: event.currentTarget.clientHeight || 800 })}
      >
        <div className="work-list-space" style={{ height: rows.length * LIST_ROW_PX }}>
          <ul className="work-list-rows" style={{ transform: `translateY(${start * LIST_ROW_PX}px)` }} aria-label={t('tasks')}>
            {rows.slice(start, end).map((row) =>
              row.kind === 'group' ? (
                <GroupRow key={`group:${row.key}`} row={row} />
              ) : (
                <TaskRow
                  key={row.task.id}
                  row={row}
                  info={props.infoOf(row.task)}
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
            <TaskRowBody info={props.infoOf(lifted)} depth={0} subtasks={0} folded={false} />
          </div>
        ) : null}
      </DragOverlay>
    </DndContext>
  );
}

function GroupRow({ row }: { row: Extract<ListRow, { kind: 'group' }> }) {
  const { setNodeRef, isOver } = useDroppable({ id: columnDropKey(row.key) });
  return (
    <li ref={setNodeRef} className={cn('work-list-group', isOver && 'work-list-over')} data-column={row.key}>
      <span className="work-column-label">{row.label}</span>
      <span className="work-column-count">{row.count}</span>
    </li>
  );
}

const TaskRow = memo(function TaskRow({
  row,
  info,
  selected,
  movable,
  onSelect,
  onOpen,
  onFold,
}: {
  row: Extract<ListRow, { kind: 'task' }>;
  info: CardInfo;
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
        aria-label={`#${row.task.id} ${row.task.title}, ${info.stage}${info.needs ? `. ${info.needs.text}` : ''}`}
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
        <TaskRowBody info={info} depth={row.depth} subtasks={row.children} folded={row.folded} onFold={onFold} />
      </div>
    </li>
  );
});
