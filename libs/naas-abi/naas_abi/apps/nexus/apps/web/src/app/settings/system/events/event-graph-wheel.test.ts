import { describe, expect, it } from 'vitest';
import { wheelZoomFactor } from './event-graph-wheel';

describe('the graph zooms with Ctrl + scroll (#1942)', () => {
  it('leaves a plain scroll to the page', () => {
    expect(wheelZoomFactor({ ctrlKey: false, metaKey: false, deltaY: -100 })).toBeNull();
    expect(wheelZoomFactor({ ctrlKey: false, metaKey: false, deltaY: 100 })).toBeNull();
  });

  it('zooms in on Ctrl or Cmd + scroll up, out on scroll down', () => {
    expect(wheelZoomFactor({ ctrlKey: true, metaKey: false, deltaY: -100 })).toBe(1.1);
    expect(wheelZoomFactor({ ctrlKey: true, metaKey: false, deltaY: 100 })).toBe(0.9);
    expect(wheelZoomFactor({ ctrlKey: false, metaKey: true, deltaY: -3 })).toBe(1.1);
  });

  it('does nothing on a scroll that does not move', () => {
    expect(wheelZoomFactor({ ctrlKey: true, metaKey: false, deltaY: 0 })).toBeNull();
  });
});
