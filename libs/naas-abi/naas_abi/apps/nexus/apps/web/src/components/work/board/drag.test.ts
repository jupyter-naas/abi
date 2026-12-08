import { closestCorners, type ClientRect, type CollisionDetection } from '@dnd-kit/core';
import { describe, expect, it } from 'vitest';

import { boardCollisions, columnDropKey, taskKey } from './drag';

type Args = Parameters<CollisionDetection>[0];

const rect = (left: number, top: number, width: number, height: number): ClientRect => ({
  left,
  top,
  width,
  height,
  right: left + width,
  bottom: top + height,
});

// Two columns of the Columns view, 272 px wide and 727 px tall; card #1 in the first one.
const REVIEW = rect(359, 128, 272, 727);
const SECURITY = rect(643, 128, 272, 727);
const CARD_1 = rect(363, 132, 264, 104);
const CARD_2 = rect(363, 244, 264, 104);

function args(collisionRect: ClientRect, rects: Record<string, ClientRect>, pointer: { x: number; y: number } | null): Args {
  const droppableRects = new Map(Object.entries(rects));
  const droppableContainers = Object.keys(rects).map((id) => ({ id, key: id, data: { current: undefined }, disabled: false }));
  return {
    active: { id: taskKey(1) },
    collisionRect,
    droppableRects,
    droppableContainers,
    pointerCoordinates: pointer,
  } as unknown as Args;
}

const ids = (found: ReturnType<CollisionDetection>) => found.map((c) => String(c.id));

describe('boardCollisions', () => {
  it('drops a card carried by the keyboard over an empty column in that column', () => {
    // Space, then →: the card is drawn over Security; there is no pointer.
    const lifted = args(rect(643, 128, 264, 104), { [taskKey(1)]: CARD_1, [columnDropKey('review')]: REVIEW, [columnDropKey('security')]: SECURITY }, null);
    expect(ids(boardCollisions(lifted))[0]).toBe(columnDropKey('security'));
    // The closest corners alone pick the card's own place: the drop would move nothing.
    expect(String(closestCorners(lifted)[0].id)).toBe(taskKey(1));
  });

  it('drops a card carried by the keyboard onto another card in the place of that card', () => {
    // Space, then ↓: the card is drawn over #2, in the same column.
    const lifted = args(CARD_2, { [taskKey(1)]: CARD_1, [taskKey(2)]: CARD_2, [columnDropKey('review')]: REVIEW }, null);
    expect(ids(boardCollisions(lifted))[0]).toBe(taskKey(2));
  });

  it('drops a card that hardly covers a card of one column in the column that it covers most', () => {
    // No pointer: the lifted card covers 7 px of #1 (Review) and most of Security.
    const lifted = args(rect(620, 132, 264, 104), { [taskKey(1)]: CARD_1, [columnDropKey('review')]: REVIEW, [columnDropKey('security')]: SECURITY }, null);
    expect(ids(boardCollisions(lifted))[0]).toBe(columnDropKey('security'));
  });

  it('takes a card in the column that the lifted card covers most before that column', () => {
    const card3 = rect(647, 132, 264, 104);
    // It covers #3 (in Security) a little and Security most; it also touches #1 (in Review).
    const lifted = args(rect(620, 180, 264, 104), { [taskKey(1)]: CARD_1, [taskKey(3)]: card3, [columnDropKey('review')]: REVIEW, [columnDropKey('security')]: SECURITY }, null);
    expect(ids(boardCollisions(lifted)).slice(0, 2)).toEqual([taskKey(3), columnDropKey('security')]);
  });

  it('takes the card under the pointer before its column', () => {
    const dragged = args(rect(600, 250, 264, 104), { [taskKey(2)]: CARD_2, [columnDropKey('review')]: REVIEW, [columnDropKey('security')]: SECURITY }, { x: 400, y: 280 });
    expect(ids(boardCollisions(dragged))).toEqual([taskKey(2), columnDropKey('review')]);
  });

  it('takes the column under the pointer when no card is there', () => {
    const dragged = args(rect(650, 400, 264, 104), { [taskKey(1)]: CARD_1, [columnDropKey('review')]: REVIEW, [columnDropKey('security')]: SECURITY }, { x: 700, y: 450 });
    expect(ids(boardCollisions(dragged))).toEqual([columnDropKey('security')]);
  });

  it('falls back to the closest corners when the card covers nothing', () => {
    const away = args(rect(2000, 2000, 264, 104), { [taskKey(1)]: CARD_1, [columnDropKey('security')]: SECURITY }, null);
    expect(ids(boardCollisions(away))).toEqual(ids(closestCorners(away)));
  });
});
