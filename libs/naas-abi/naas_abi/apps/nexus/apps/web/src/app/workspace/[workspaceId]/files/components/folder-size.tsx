'use client';

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import {
  folderStatsCache,
  formatFolderStats,
  type FolderStatsBatcher,
  type FolderStatsCache,
  type FolderStatsEntry,
  type StatsContext,
} from '../lib/folder-stats';

/** What is known of a folder's size, kept current as the cache changes. */
export function useFolderStatsEntry(
  context: StatsContext | null,
  path: string,
  cache: FolderStatsCache = folderStatsCache,
): FolderStatsEntry | undefined {
  const read = useCallback(() => (context ? cache.get(context, path) : undefined), [cache, context, path]);
  return useSyncExternalStore(cache.subscribe, read, () => undefined);
}

/**
 * A folder row's size (#1786 S3): asked through the view's batcher once the row is
 * in view (a hidden row, the other layout's, never is), and again when a write drops
 * it. A dash while it loads, or when it cannot be known.
 */
export function FolderSizeLabel({
  path,
  context,
  batcher,
}: {
  path: string;
  context: StatsContext | null;
  batcher: FolderStatsBatcher | null;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  const [visible, setVisible] = useState(false);
  const entry = useFolderStatsEntry(context, path);
  const t = useTranslations('files.folderStats');
  const text = useText();

  useEffect(() => {
    const element = ref.current;
    if (!element || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver((records) => {
      setVisible(records.some((record) => record.isIntersecting));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (visible && !entry && batcher) batcher.request(path);
  }, [visible, entry, batcher, path]);

  const label = entry?.stats ? text(formatFolderStats(entry.stats)) : '—';
  const title = entry ? (entry.stats || !entry.error ? undefined : text(entry.error)) : t('loadingSize');
  return (
    <span ref={ref} title={title} data-testid="folder-size">
      {label}
    </span>
  );
}
