import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { currentToasts, dismissToast } from '@/components/ui/toast';
import { signOut } from './sign-out';

const session = vi.hoisted(() => ({ logout: vi.fn() }));
vi.mock('@/stores/auth', () => ({ useAuthStore: { getState: () => ({ logout: session.logout }) } }));

describe('signing out from a page', () => {
  const leave = vi.fn();
  beforeEach(() => {
    leave.mockReset();
    session.logout.mockReset();
  });
  afterEach(() => currentToasts().forEach((t) => dismissToast(t.id)));

  it('leaves the page once the session is over', async () => {
    let end!: (outcome: string) => void;
    session.logout.mockReturnValue(new Promise((resolve) => { end = resolve; }));
    const out = signOut(leave);
    await Promise.resolve();
    expect(leave).not.toHaveBeenCalled();
    end('ended');
    expect(await out).toBe(true);
    expect(leave).toHaveBeenCalledOnce();
    expect(currentToasts()).toEqual([]);
  });

  it('lets the browser go to the provider', async () => {
    session.logout.mockResolvedValue('leaving');
    expect(await signOut(leave)).toBe(true);
    expect(leave).not.toHaveBeenCalled();
  });

  it('tells the person that they are still signed in, and stays', async () => {
    session.logout.mockResolvedValue('failed');
    expect(await signOut(leave)).toBe(false);
    expect(leave).not.toHaveBeenCalled();
    expect(currentToasts().map((t) => t.tone)).toEqual(['error']);
  });

  it('says nothing when nobody asked for it', async () => {
    session.logout.mockResolvedValue('failed');
    expect(await signOut(leave, { asked: false })).toBe(false);
    expect(currentToasts()).toEqual([]);
  });

  it('says that it is under way when the API is slow, once for two clicks', async () => {
    vi.useFakeTimers();
    try {
      let end!: (outcome: string) => void;
      session.logout.mockReturnValue(new Promise((resolve) => { end = resolve; }));
      const out = signOut(leave);
      const second = signOut(leave);
      expect(currentToasts()).toEqual([]);
      await vi.advanceTimersByTimeAsync(20_000);
      expect(currentToasts().map((t) => t.tone)).toEqual(['info']);
      end('failed');
      expect([await out, await second]).toEqual([false, false]);
      expect(currentToasts().map((t) => t.tone)).toEqual(['error']);
      expect(session.logout).toHaveBeenCalledOnce();
    } finally {
      vi.useRealTimers();
    }
  });
});
