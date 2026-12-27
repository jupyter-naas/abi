import { useCallback, useEffect, useRef, useState } from 'react';
import { failureText, msg, type Text } from '@/i18n/message';
import { TIMELINE_PAGE, type TimelineAnswer, type TimelineItem } from '@/lib/graph-timeline';
import type { ReadExplorer } from './use-explorer-read';

export interface TimelinePages {
  items: TimelineItem[];
  properties: Record<string, string>;
  /** More rows can be read (`more`). */
  hasMore: boolean;
  loading: boolean;
  error: Text | null;
  more: () => void;
}

/** The pages of one Timeline read, from the first again when it changes; `null` reads nothing. */
export function useTimelinePages(read: ReadExplorer, body: Record<string, unknown> | null): TimelinePages {
  const key = body && JSON.stringify(body);
  const [answer, setAnswer] = useState<TimelineAnswer | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const running = useRef<AbortController | null>(null);
  const load = useCallback(
    async (offset: number) => {
      running.current?.abort();
      if (!key) return;
      const controller = new AbortController();
      running.current = controller;
      setLoading(true);
      setError(null);
      try {
        const page = await read<TimelineAnswer>('timeline', { limit: TIMELINE_PAGE, ...JSON.parse(key), offset }, controller.signal);
        if (controller.signal.aborted) return;
        setAnswer((current) => {
          if (!offset || !current) return page;
          const known = new Set(current.items.map((item) => item.uri));
          return {
            items: [...current.items, ...page.items.filter((item) => !known.has(item.uri))],
            next_offset: page.next_offset,
            properties: { ...current.properties, ...page.properties },
          };
        });
      } catch (reason) {
        if (!controller.signal.aborted) setError(failureText(reason, msg('graph.timelineMode.failed')));
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    },
    [read, key],
  );
  useEffect(() => {
    setAnswer(null);
    setError(null);
    setLoading(!!key);
    // A date typed digit by digit asks once.
    const wait = window.setTimeout(() => void load(0), 200);
    return () => {
      window.clearTimeout(wait);
      running.current?.abort();
    };
  }, [load, key]);
  const next = answer?.next_offset ?? null;
  return {
    items: answer?.items ?? [],
    properties: answer?.properties ?? {},
    hasMore: next !== null,
    loading,
    error,
    more: () => {
      if (next !== null) void load(next);
    },
  };
}
