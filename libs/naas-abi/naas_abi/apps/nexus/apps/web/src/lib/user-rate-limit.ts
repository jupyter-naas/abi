/**
 * How many outbound fetches one signed-in user may have the web app's own server
 * routes make for them (`/api/image-data`, `/api/link-preview`), so that none of
 * them turns this server into a fetch proxy (#904, Gn8).
 *
 * A sliding window per user, in this process's memory: a deployment running several
 * web processes allows that many times the limit. A refused request is not counted.
 * The limits are read once from the environment (0 turns one off):
 *
 * - `NEXUS_WEB_IMAGE_FETCHES_PER_MINUTE` (default 120): remote images, not the
 *   repository's own.
 * - `NEXUS_WEB_LINK_PREVIEWS_PER_MINUTE` (default 60).
 */

import { NextResponse } from 'next/server';

const MAX_USERS = 10_000;

export type Taken = { ok: true } | { ok: false; retryAfter: number };

export class UserRateLimit {
  private readonly starts = new Map<string, number[]>();

  constructor(
    readonly name: string,
    private perWindow: number,
    readonly windowMs = 60_000,
    private readonly clock: () => number = Date.now,
  ) {}

  /** Count one start for `userId`, or say in how many seconds one is allowed. */
  take(userId: string): Taken {
    if (this.perWindow <= 0) return { ok: true };
    const now = this.clock();
    const kept = (this.starts.get(userId) ?? []).filter((at) => now - at < this.windowMs);
    if (kept.length >= this.perWindow) {
      this.starts.set(userId, kept);
      return { ok: false, retryAfter: Math.max(1, Math.ceil((kept[0] + this.windowMs - now) / 1000)) };
    }
    kept.push(now);
    this.starts.delete(userId); // re-inserted last: the map's oldest users come first
    this.starts.set(userId, kept);
    if (this.starts.size > MAX_USERS) {
      const oldest = this.starts.keys().next().value;
      if (oldest !== undefined) this.starts.delete(oldest);
    }
    return { ok: true };
  }

  /** Forget every start, with a new limit if given (tests). */
  reset(perWindow?: number): void {
    this.starts.clear();
    if (perWindow !== undefined) this.perWindow = perWindow;
  }
}

/** A non-negative integer from the environment variable `name`, else `fallback`. */
export function limitFromEnv(name: string, fallback: number): number {
  const raw = process.env[name];
  if (raw === undefined || raw.trim() === '') return fallback;
  const value = Number(raw);
  return Number.isInteger(value) && value >= 0 ? value : fallback;
}

export const IMAGE_FETCHES = new UserRateLimit(
  'image fetches',
  limitFromEnv('NEXUS_WEB_IMAGE_FETCHES_PER_MINUTE', 120),
);
export const LINK_PREVIEWS = new UserRateLimit(
  'link previews',
  limitFromEnv('NEXUS_WEB_LINK_PREVIEWS_PER_MINUTE', 60),
);

/** The 429 a route answers once `limit` refused its caller. */
export function tooManyRequests(limit: UserRateLimit, retryAfter: number): NextResponse {
  return NextResponse.json(
    { error: `Too many ${limit.name}: try again in ${retryAfter} seconds` },
    {
      status: 429,
      headers: { 'Retry-After': String(retryAfter), 'Cache-Control': 'private, no-store' },
    },
  );
}
