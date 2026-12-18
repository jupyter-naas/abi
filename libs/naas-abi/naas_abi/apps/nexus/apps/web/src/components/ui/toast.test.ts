import { afterEach, describe, expect, it, vi } from 'vitest';
import { currentToasts, dismissToast, toast, toastDuration } from './toast';

afterEach(() => {
  for (const t of currentToasts()) dismissToast(t.id);
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('toastDuration', () => {
  it('is a few seconds, errors twice as long, or what the toast asks', () => {
    expect(toastDuration({ tone: 'info' })).toBe(4200);
    expect(toastDuration({ tone: 'error' })).toBe(8400);
    expect(toastDuration({ tone: 'success', duration: 10_000 })).toBe(10_000);
    expect(toastDuration({ tone: 'success', duration: 0 })).toBe(0);
  });
});

describe('toast', () => {
  it('keeps a toast of duration 0 until it is dismissed, with its action', () => {
    vi.useFakeTimers();
    vi.stubGlobal('window', globalThis);
    const onClick = vi.fn();
    const id = toast({ tone: 'success', title: 'Ready', duration: 0, action: { label: 'Download', onClick } });
    const other = toast({ title: 'Gone soon' });
    vi.advanceTimersByTime(60_000);
    expect(currentToasts().map((t) => t.id)).toEqual([id]);
    expect(currentToasts()[0].action?.label).toBe('Download');
    dismissToast(id);
    expect(currentToasts()).toEqual([]);
    expect(other).toBeGreaterThan(id);
  });
});
