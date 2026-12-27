import { getViewportForBounds } from '@xyflow/react';
import { describe, expect, it } from 'vitest';
import { FLOW_PADDING } from './flow-framing';

describe('FLOW_PADDING', () => {
  it.each(Object.entries(FLOW_PADDING))('keeps a margin around the %s', (_, padding) => {
    const canvas = { width: 1000, height: 600 };
    const { x, zoom } = getViewportForBounds({ x: 0, y: 0, width: 2000, height: 1000 }, canvas.width, canvas.height, 0.05, 2.5, padding);
    expect(x).toBeGreaterThan(30);
    expect(canvas.width - (x + 2000 * zoom)).toBeGreaterThan(30);
  });
});
