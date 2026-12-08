'use client';

/**
 * The Activity page live, in React: `useLiveEvents` keeps one stream open while the page is
 * live (and picks up from the newest event it holds when the stream ends), and `LiveToggle`
 * shows Live / Paused, or that live is unavailable and Refresh is the way to update. The page
 * has one Live, in its header's top-right corner; each tab reports its stream's state to it.
 */
import { useEffect, useRef, useState } from 'react';
import { Pause, Play } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import type { LiveQuery, LiveStream } from './activity-live';

export type LiveState =
  | { state: 'paused' }
  | { state: 'connecting' }
  | { state: 'live' }
  | { state: 'unavailable'; reason: string };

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
  const [state, setState] = useState<LiveState>({ state: enabled ? 'connecting' : 'paused' });
  const latest = useRef({ query, afterSeq, onEvents });
  latest.current = { query, afterSeq, onEvents };

  useEffect(() => {
    if (!enabled) {
      setState({ state: 'paused' });
      return;
    }
    const controller = new AbortController();
    let stopped = false;
    setState({ state: 'connecting' });
    void (async () => {
      // A stream ends at its time limit: the next one picks up from the newest event held.
      while (!controller.signal.aborted && !stopped) {
        try {
          await stream(
            { ...latest.current.query, afterSeq: latest.current.afterSeq },
            (frame) => {
              if (controller.signal.aborted) return;
              if (frame.type === 'events') {
                if (frame.events.length) latest.current.onEvents(frame.events);
              } else if (frame.state === 'live') {
                setState({ state: 'live' });
              } else if (frame.state === 'unavailable') {
                stopped = true;
                setState({ state: 'unavailable', reason: frame.reason ?? 'The event log cannot be streamed' });
              }
            },
            controller.signal,
          );
        } catch (error) {
          if (controller.signal.aborted) return;
          setState({ state: 'unavailable', reason: error instanceof Error ? error.message : String(error) });
          return;
        }
      }
    })();
    return () => controller.abort();
  }, [stream, enabled, queryKey]);

  return state;
}

/** Live / Paused: what the page does with the events stored from now on. */
export function LiveToggle({
  live,
  paused,
  onPaused,
  onRetry,
  off,
}: {
  live: LiveState;
  paused: boolean;
  onPaused: (paused: boolean) => void;
  /** Read again and try live again (the page's Refresh). */
  onRetry: () => void;
  /** Why live does not apply here (a frame in the past): the toggle is off, and says so. */
  off?: string;
}) {
  if (off) {
    return (
      <Button variant="secondary" size="sm" className="activity-live-toggle" data-live="off" aria-pressed={false} title={off} disabled>
        <Play size={13} aria-hidden="true" />
        <span className="activity-live-dot" aria-hidden="true" />
        Live
      </Button>
    );
  }
  const unavailable = live.state === 'unavailable';
  const label = paused ? 'Paused' : unavailable ? 'Live unavailable' : 'Live';
  const hint = paused
    ? 'Paused: new events wait for Live or Refresh'
    : unavailable
      ? `${live.reason}. Click to refresh and try live again.`
      : live.state === 'live'
        ? 'Live: new events appear as they are stored. Click to pause.'
        : 'Connecting…';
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
