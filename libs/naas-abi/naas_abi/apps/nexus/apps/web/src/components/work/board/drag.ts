'use client';

/**
 * The drag of the board's cards and rows (`@dnd-kit`), the same in both views:
 *
 * - a mouse drag starts after 6 px, so a click still selects and opens;
 * - a finger needs a long press (250 ms): a swipe scrolls the board;
 * - from the keyboard, Space picks the focused card up, the arrows carry it, Space drops it and
 *   Escape puts it back. Enter stays "open". `m` and Alt+↑/↓ do the same moves without a drag.
 *
 * Ids: a task is `task:<id>`, a column (or a List group) `column:<key>`.
 */
import { useMemo } from 'react';
import {
  KeyboardSensor,
  MouseSensor,
  TouchSensor,
  closestCorners,
  pointerWithin,
  rectIntersection,
  useSensor,
  useSensors,
  type ClientRect,
  type Collision,
  type CollisionDetection,
  type UniqueIdentifier,
} from '@dnd-kit/core';
import { sortableKeyboardCoordinates } from '@dnd-kit/sortable';
import { msg, translate } from '@/i18n/message';

export const taskKey = (id: number) => `task:${id}`;
export const columnDropKey = (key: string) => `column:${key}`;

export type DropTarget = { type: 'task'; id: number } | { type: 'column'; key: string };

/** What a drag id names. */
export function parseDropId(id: UniqueIdentifier | null | undefined): DropTarget | null {
  if (id === null || id === undefined) return null;
  const text = String(id);
  if (text.startsWith('task:')) {
    const value = Number(text.slice('task:'.length));
    return Number.isInteger(value) && value > 0 ? { type: 'task', id: value } : null;
  }
  if (text.startsWith('column:')) return { type: 'column', key: text.slice('column:'.length) };
  return null;
}

const isCard = (id: UniqueIdentifier) => String(id).startsWith('task:');

/** Cards before columns; else the order the detection gave. */
const cardsFirst = (found: Collision[]) => [...found].sort((a, b) => Number(isCard(b.id)) - Number(isCard(a.id)));

/** Whether the middle of `inner` is in `outer`. */
function centreIn(inner: ClientRect, outer: ClientRect): boolean {
  const x = inner.left + inner.width / 2;
  const y = inner.top + inner.height / 2;
  return x >= outer.left && x <= outer.right && y >= outer.top && y <= outer.bottom;
}

/**
 * `covered` (most covered first) with the column covered most first, and before it the cards
 * in that column, most covered first: a card of another column never wins over the column
 * that the lifted card covers most. With no column covered, the order stays.
 */
export function coveredColumnFirst(covered: Collision[], rects: ReadonlyMap<UniqueIdentifier, ClientRect | undefined>): Collision[] {
  const column = covered.find((found) => !isCard(found.id));
  const area = column ? rects.get(column.id) : undefined;
  if (!column || !area) return covered;
  const cards = covered.filter((found) => {
    const card = isCard(found.id) ? rects.get(found.id) : undefined;
    return card !== undefined && centreIn(card, area);
  });
  return [...cards, column, ...covered.filter((found) => found !== column && !cards.includes(found))];
}

/**
 * What a card is dropped on: the card under the pointer, else the column under it. With no
 * pointer over a card or a column (the keyboard, or the gap between columns): the column that
 * the lifted card covers most, or a card that it covers in that column, else the closest
 * corners. A card wins over its column, so a drop in a column takes the place of the card it
 * is over; a card of another column that it hardly covers does not.
 *
 * The closest corners alone are not enough for the keyboard: a card carried over an empty
 * column is nearer, by its corners, to its own place than to that tall column, so the drop
 * would move nothing.
 */
export const boardCollisions: CollisionDetection = (args) => {
  const under = pointerWithin(args);
  if (under.length > 0) return cardsFirst(under);
  const covered = rectIntersection(args);
  if (covered.length > 0) return coveredColumnFirst(covered, args.droppableRects);
  return closestCorners(args);
};

const MOUSE = { activationConstraint: { distance: 6 } };
const TOUCH = { activationConstraint: { delay: 250, tolerance: 8 } };
// Space picks up and drops; Enter stays "open".
const KEYS = { start: ['Space'], cancel: ['Escape'], end: ['Space'] };

/** The same sensors on every render: new ones would give every card new listeners. */
export function useCardSensors() {
  const keyboard = useMemo(() => ({ coordinateGetter: sortableKeyboardCoordinates, keyboardCodes: KEYS }), []);
  return useSensors(useSensor(MouseSensor, MOUSE), useSensor(TouchSensor, TOUCH), useSensor(KeyboardSensor, keyboard));
}

/** A dropped card settles into place. */
export const DROP_ANIMATION = { duration: 160, easing: 'cubic-bezier(0.2, 0.9, 0.3, 1)' };

/** A card's or a column's key, for a screen reader: "task #12", "column scoping". */
function dropWords(id: UniqueIdentifier): string {
  const [kind, name] = String(id).split(/:(.*)/s);
  if (kind === 'task') return translate(msg('work.drag.task', { id: name }));
  if (kind === 'column') return translate(msg('work.drag.column', { id: name }));
  return String(id);
}

/** Screen reader words for a drag (dnd-kit's live region). */
export const DRAG_ANNOUNCEMENTS = {
  onDragStart: ({ active }: { active: { id: UniqueIdentifier } }) => translate(msg('work.drag.pickedUp', { what: dropWords(active.id) })),
  onDragOver: ({ over }: { over: { id: UniqueIdentifier } | null }) =>
    translate(over ? msg('work.drag.over', { what: dropWords(over.id) }) : msg('work.drag.overNothing')),
  onDragEnd: ({ over }: { over: { id: UniqueIdentifier } | null }) =>
    translate(over ? msg('work.drag.dropped', { what: dropWords(over.id) }) : msg('work.drag.droppedNothing')),
  onDragCancel: () => translate(msg('work.drag.cancelled')),
};
