'use client';

/**
 * The Activity page live, in React: `useLiveEvents` keeps one stream open while the page is
 * live (and picks up from the newest event it holds when the stream ends), and `LiveToggle`
 * shows Live / Paused, or that live is unavailable and Refresh is the way to update. The page
 * has one Live, in its header's top-right corner; each tab reports its stream's state to it.
 * `useLiveStream` is the same for any stream: the Requests page's (#1916) uses it.
 */
import { useEffect, useRef, useState } from 'react';
import { Pause, Play } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, UserError, type Text } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import type { LiveQuery, LiveStream } from './activity-live';

export type LiveState =
  | { state: 'paused' }
  | { state: 'connecting' }
  | { state: 'live' }
  | { state: 'unavailable'; reason: Text };

/** A live stream's frames, whatever it carries (events, requests): its state, and what came. */
export type StreamFrame<E> =
  | { type: 'status'; state: 'live'; seq?: number }
  | { type: 'status'; state: 'ended' | 'unavailable'; reason?: string }
  | { type: 'events'; events: E[]; dropped: number; gap?: boolean };

/** Opens one stream of `query`; resolves when it ends, rejects when it cannot be read. */
export type Stream<Q, E> = (query: Q, onFrame: (frame: StreamFrame<E>) => void, signal: AbortSignal) => Promise<void>;

/**
 * One stream open while `enabled`; when it ends (its time limit), the next one opens with the
 * query as it is then (the newest item held, say), so nothing is missed. The state it returns
 * feeds the page's `LiveToggle`.
 */
export function useLiveStream<Q, E>({
  stream,
  enabled,
  query,
  queryKey,
  onEvents,
}: {
  stream: Stream<Q, E>;
  /** Live, and the page has read what it shows: the stream adds to it. */
  enabled: boolean;
  /** Read when a stream opens. */
  query: Q;
  /** The query's identity: another one opens another stream. */
  queryKey: string;
  onEvents: (events: E[]) => void;
}): LiveState {
  const [state, setState] = useState<LiveState>({ state: enabled ? 'connecting' : 'paused' });
  const latest = useRef({ query, onEvents });
  latest.current = { query, onEvents };

  useEffect(() => {
    if (!enabled) {
      setState({ state: 'paused' });
      return;
    }
    const controller = new AbortController();
    let stopped = false;
    setState({ state: 'connecting' });
    void (async () => {
      // A stream ends at its time limit: the next one picks up from what is held then.
      while (!controller.signal.aborted && !stopped) {
        try {
          await stream(
            latest.current.query,
            (frame) => {
              if (controller.signal.aborted) return;
              if (frame.type === 'events') {
                if (frame.events.length) latest.current.onEvents(frame.events);
              } else if (frame.state === 'live') {
                setState({ state: 'live' });
              } else if (frame.state === 'unavailable') {
                stopped = true;
                setState({ state: 'unavailable', reason: frame.reason ?? msg('activity.live.cannotStream') });
              }
            },
            controller.signal,
          );
        } catch (error) {
          if (controller.signal.aborted) return;
          setState({
            state: 'unavailable',
            // The refusal it knows (`UserError`), else what the browser said.
            reason: error instanceof UserError ? error.text : error instanceof Error ? error.message : String(error),
          });
          return;
        }
      }
    })();
    return () => controller.abort();
  }, [stream, enabled, queryKey]);

  return state;
}

/** The Activity page's stream: the events stored from now on, from the newest one held. */
export function useLiveEvents({
  stream,
  enabled,
  query,
  queryKey,
  afterSeq,
  onEvents,
}: {
  stream: LiveStream;
  /** Live, and the page has read what it shows: the stream adds to it. */
  enabled: boolean;
  query: Omit<LiveQuery, 'afterSeq'>;
  /** The query's identity: another one opens another stream. */
  queryKey: string;
  /** The newest event held, read when a stream opens. */
  afterSeq: number | null;
  onEvents: (events: PlatformEvent[]) => void;
}): LiveState {
  return useLiveStream<LiveQuery, PlatformEvent>({ stream, enabled, query: { ...query, afterSeq }, queryKey, onEvents });
}

/** Live / Paused: what the page does with the events stored from now on. */
export function LiveToggle({
  live,
  paused,
  onPaused,
  onRetry,
  off,
  noun = 'events',
}: {
  live: LiveState;
  paused: boolean;
  onPaused: (paused: boolean) => void;
  /** Read again and try live again (the page's Refresh). */
  onRetry: () => void;
  /** Why live does not apply here (a frame in the past): the toggle is off, and says so. */
  off?: string;
  /** What arrives live, in its hints: events (Activity), requests (Requests). */
  noun?: 'events' | 'requests';
}) {
  const t = useTranslations('activity.live');
  const text = useText();
  if (off) {
    return (
      <Button variant="secondary" size="sm" className="activity-live-toggle" data-live="off" aria-pressed={false} title={off} disabled>
        <Play size={13} aria-hidden="true" />
        <span className="activity-live-dot" aria-hidden="true" />
        {t('live')}
      </Button>
    );
  }
  const unavailable = live.state === 'unavailable';
  const label = paused ? t('paused') : unavailable ? t('unavailable') : t('live');
  const hint = paused
    ? t('pausedHint', { noun })
    : unavailable
      ? t('unavailableHint', { reason: text(live.reason) })
      : live.state === 'live'
        ? t('liveHint', { noun })
        : t('connecting');
  return (
    <Button
      variant="secondary"
      size="sm"
      className="activity-live-toggle"
      data-live={paused ? 'paused' : live.state}
      aria-pressed={!paused}
      title={hint}
      onClick={() => (unavailable && !paused ? onRetry() : onPaused(!paused))}
    >
      {paused ? <Play size={13} aria-hidden="true" /> : <Pause size={13} aria-hidden="true" />}
      <span className="activity-live-dot" aria-hidden="true" />
      {label}
    </Button>
  );
}
