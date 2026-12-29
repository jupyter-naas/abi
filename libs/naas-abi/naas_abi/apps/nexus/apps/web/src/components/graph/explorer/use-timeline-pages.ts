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

interface Pages {
  /** The read they answer: another one's are never shown. */
  key: string;
  answer: TimelineAnswer | null;
  loading: boolean;
  error: Text | null;
}
const NONE: TimelineAnswer = { items: [], next_offset: null, properties: {} };

/** The pages of one Timeline read, from the first again when it changes; `null` reads nothing. */
export function useTimelinePages(read: ReadExplorer, body: Record<string, unknown> | null): TimelinePages {
  const key = body && JSON.stringify(body);
  const [pages, setPages] = useState<Pages | null>(null);
  const running = useRef<AbortController | null>(null);
  const load = useCallback(
    async (offset: number) => {
      running.current?.abort();
      if (!key) return;
      const controller = new AbortController();
      running.current = controller;
      const update = (change: (answer: TimelineAnswer | null) => Partial<Pages>) => {
        if (controller.signal.aborted) return;
        setPages((current) => {
          const answer = offset && current?.key === key ? current.answer : null;
          return { key, answer, loading: false, error: null, ...change(answer) };
        });
      };
      update(() => ({ loading: true }));
      try {
        const page = await read<TimelineAnswer>('timeline', { limit: TIMELINE_PAGE, ...JSON.parse(key), offset }, controller.signal);
        update((answer) => {
          if (!answer) return { answer: page };
          const known = new Set(answer.items.map((item) => item.uri));
          return {
            answer: {
              items: [...answer.items, ...page.items.filter((item) => !known.has(item.uri))],
              next_offset: page.next_offset,
              properties: { ...answer.properties, ...page.properties },
            },
          };
        });
      } catch (reason) {
        update(() => ({ error: failureText(reason, msg('graph.timelineMode.failed')) }));
      }
    },
    [read, key],
  );
  useEffect(() => {
    // A date typed digit by digit asks once.
    const wait = window.setTimeout(() => void load(0), 200);
    return () => {
      window.clearTimeout(wait);
      running.current?.abort();
    };
  }, [load]);
  const current = pages?.key === key ? pages : null;
  const { items, next_offset: next, properties } = current?.answer ?? NONE;
  return {
    items,
    properties,
    hasMore: next !== null,
    loading: !!key && (current?.loading ?? true),
    error: current?.error ?? null,
    more: () => {
      if (next !== null) void load(next);
    },
  };
}
