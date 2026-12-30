'use client';

/**
 * The Columns view: one board for every project shown. Each column holds the tasks of every
 * project in a column of that name (`boardColumns`). A card dropped in another column moves to
 * the column of that name in its own workflow; a workflow with no such column refuses the drop,
 * and says why. In its own column, a card takes the place it is dropped at (not in a final
 * column, which lists the newest arrival first).
 *
 * A column shows its first cards, and more as a person comes near their end: a board of 1,000 tasks
 * stays quick. An empty
 * column keeps its name and its place to drop, and gives its room to the others.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { DndContext, DragOverlay, useDroppable, type DragEndEvent, type DragStartEvent } from '@dnd-kit/core';
import { SortableContext, useSortable, verticalListSortingStrategy } from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { dropMove, type BoardColumn } from '@/lib/work/board-model';
import type { Task, Workflow } from '@/lib/work/types';
import {
  DRAG_ANNOUNCEMENTS,
  DROP_ANIMATION,
  boardCollisions,
  columnDropKey,
  parseDropId,
  taskKey,
  useCardSensors,
} from './drag';
import { TaskCardBody, useCardName, type CardInfo, type CardLook } from './task-card';

/** The cards a column shows at first, and adds each time its end comes near (or by "Show more"). */
export const CARDS_PER_COLUMN = 30;
/** How far from the end more cards come. */
const NEAR_END_PX = 900;

export interface BoardViewProps {
  infoOf: (task: Task) => CardInfo;
  look: CardLook;
  workflowOf: (task: Task) => Workflow | null;
  selected: number | null;
  /** Whether the caller may move the task (it is draggable). */
  canMove: (task: Task) => boolean;
  onSelect: (taskId: number) => void;
  /** Open in the side panel (or at full size on a phone). */
  onOpen: (taskId: number) => void;
  onMove: (task: Task, stage: string, before: number | null) => void;
  onRefuse: (reason: string) => void;
  /** A card is lifted (the board's keys then leave the keyboard to the drag). */
  onLift: (lifted: boolean) => void;
  /** Make a task in this column; null: the caller may make none. */
  onNewTask: ((column: BoardColumn) => void) | null;
}

/** Whether a new task may start in the column: a stage of a workflow, not its last. */
export function takesNewTask(column: Pick<BoardColumn, 'final' | 'ids'>): boolean {
  return !column.final && column.ids.size > 0;
}

export function ColumnsView({ columns, ...props }: BoardViewProps & { columns: BoardColumn[] }) {
  const { onMove, onRefuse, onLift, workflowOf } = props;
  const sensors = useCardSensors();
  const [lifted, setLifted] = useState<Task | null>(null);
  const byTask = useMemo(() => {
    const found = new Map<number, { task: Task; column: BoardColumn }>();
    for (const column of columns) for (const task of column.tasks) found.set(task.id, { task, column });
    return found;
  }, [columns]);

  const onDragStart = (event: DragStartEvent) => {
    const target = parseDropId(event.active.id);
    setLifted(target?.type === 'task' ? (byTask.get(target.id)?.task ?? null) : null);
    onLift(true);
  };

  const onDragEnd = (event: DragEndEvent) => {
    setLifted(null);
    onLift(false);
    const dragged = parseDropId(event.active.id);
    const over = parseDropId(event.over?.id);
    if (dragged?.type !== 'task' || !over) return;
    // A card no longer shown (filtered out meanwhile) moves nothing.
    const task = byTask.get(dragged.id)?.task;
    if (!task) return;
    const column = over.type === 'column' ? columns.find((c) => c.key === over.key) : byTask.get(over.id)?.column;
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
      <div className="work-columns" data-card-lifted={lifted ? '' : undefined} data-testid="work-columns">
        {columns.map((column) => (
          <ColumnView key={column.key} column={column} lifted={lifted} {...props} />
        ))}
      </div>
      <DragOverlay dropAnimation={DROP_ANIMATION}>
        {lifted ? (
          <div className="work-card work-card-overlay">
            <TaskCardBody info={props.infoOf(lifted)} look={props.look} />
          </div>
        ) : null}
      </DragOverlay>
    </DndContext>
  );
}

const ColumnView = memo(function ColumnView({
  column,
  lifted,
  ...props
}: BoardViewProps & { column: BoardColumn; lifted: Task | null }) {
  const tr = useTranslations('work.card');
  const { setNodeRef, isOver } = useDroppable({ id: columnDropKey(column.key) });
  const [limit, setLimit] = useState(CARDS_PER_COLUMN);
  const selectedAt = props.selected === null ? -1 : column.tasks.findIndex((task) => task.id === props.selected);
  // The selected card always shows: j / k may walk past the first cards.
  const shown = column.tasks.slice(0, Math.max(limit, selectedAt + 1));
  // Stable while the same cards show: a new list makes every card measure itself again.
  const ids = shown.map((task) => task.id).join(',');
  const items = useMemo(() => (ids ? ids.split(',').map((id) => taskKey(Number(id))) : []), [ids]);
  // While a card is lifted, a column its workflow lacks is dimmed: it refuses the drop.
  const refuses =
    lifted !== null && !column.tasks.some((t) => t.id === lifted.id) && !column.ids.has(props.workflowOf(lifted)?.id ?? -1);
  const more = column.tasks.length - shown.length;

  const empty = column.tasks.length === 0;
  const { onNewTask } = props;
  const end = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const button = end.current;
    if (!button || typeof IntersectionObserver === 'undefined') return;
    const seen = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) setLimit(shown.length + CARDS_PER_COLUMN);
      },
      { root: button.closest('.work-column-body'), rootMargin: `${NEAR_END_PX}px 0px` },
    );
    seen.observe(button);
    return () => seen.disconnect();
    // Again after each addition: the end may still be near.
  }, [shown.length, more]);

  return (
    <section
      className={cn('work-column', refuses && 'work-column-refuses')}
      aria-label={tr('columnTasks', { column: column.label, count: column.tasks.length })}
      data-column={column.key}
      data-empty={empty || undefined}
    >
      <header className="work-column-header">
        <h2 className="work-column-label">{column.label}</h2>
        <span className="work-column-count">{column.tasks.length}</span>
      </header>
      <div ref={setNodeRef} className={cn('work-column-body', isOver && !refuses && 'work-column-over')}>
        {!empty && (
          <ul className="work-column-cards">
            <SortableContext items={items} strategy={verticalListSortingStrategy}>
              {shown.map((task) => (
                <SortableCard
                  key={task.id}
                  task={task}
                  info={props.infoOf(task)}
                  look={props.look}
                  selected={props.selected === task.id}
                  movable={props.canMove(task)}
                  onSelect={props.onSelect}
                  onOpen={props.onOpen}
                />
              ))}
            </SortableContext>
          </ul>
        )}
        {more > 0 && (
          <Button ref={end} variant="ghost" size="sm" className="work-column-add" onClick={() => setLimit((n) => n + CARDS_PER_COLUMN)}>
            {tr('showMore', { count: Math.min(more, CARDS_PER_COLUMN), more })}
          </Button>
        )}
        {onNewTask && takesNewTask(column) && (
          <Button
            variant="ghost"
            size="sm"
            className="work-column-add"
            aria-label={tr('newTaskIn', { column: column.label })}
            title={empty ? tr('newTaskIn', { column: column.label }) : undefined}
            onClick={() => onNewTask(column)}
          >
            <Plus size={14} aria-hidden="true" />
            {empty ? null : tr('newTask')}
          </Button>
        )}
      </div>
    </section>
  );
});

const SortableCard = memo(function SortableCard({
  task,
  info,
  look,
  selected,
  movable,
  onSelect,
  onOpen,
}: {
  task: Task;
  info: CardInfo;
  look: CardLook;
  selected: boolean;
  movable: boolean;
  onSelect: (taskId: number) => void;
  onOpen: (taskId: number) => void;
}) {
  const tr = useTranslations('work.card');
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: taskKey(task.id),
    disabled: !movable,
  });
  const style: CSSProperties = { transform: CSS.Translate.toString(transform), transition };
  const select = useCallback(() => onSelect(task.id), [onSelect, task.id]);
  const name = useCardName(info, look.stage);
  return (
    <li ref={setNodeRef} style={style} className={cn('work-card-item', isDragging && 'work-card-dragging')}>
      <div
        {...attributes}
        {...listeners}
        role="button"
        // One card is in the Tab order: the selected one (j / k move it).
        tabIndex={selected ? 0 : -1}
        aria-pressed={selected}
        aria-roledescription={movable ? tr('draggable') : tr('task')}
        aria-label={name}
        className={cn('work-card', selected && 'work-card-selected')}
        data-work-card=""
        data-task-id={task.id}
        onFocus={select}
        onClick={() => {
          select();
          onOpen(task.id);
        }}
      >
        <TaskCardBody info={info} look={look} />
      </div>
    </li>
  );
});
