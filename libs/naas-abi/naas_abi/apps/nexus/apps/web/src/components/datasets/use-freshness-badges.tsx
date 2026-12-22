'use client';

/**
 * The dashboard's freshness badges (`namespaceBadges`, `tableBadges`) from the namespaces'
 * lineage (`useNamespaceJobs`): a table is Fresh or Stale by its module's schedule, a
 * namespace "N stale" or Fresh. Nothing when the schedule or the last change is unknown.
 */
import { useCallback, type ReactNode } from 'react';
import { useNow } from '@/app/settings/system/data/data-ui';
import { useText } from '@/i18n/message';
import { FreshnessBadge, NamespaceFreshnessBadge } from './dataset-freshness-badge';
import { freshness, namespaceFreshness, namespaceFreshnessLabel } from './dataset-freshness';
import type { NamespaceLineage } from './dataset-lineage-model';
import type { DatasetInfo } from './datasets-types';

export function useFreshnessBadges(
  lineageFor: (namespace: string) => NamespaceLineage,
  fixedNow?: number,
): {
  namespaceBadges: (namespace: string, tables: DatasetInfo[]) => ReactNode;
  /** The namespace badge's text ("Fresh", "2 stale"), null when unknown. */
  namespaceFreshnessText: (namespace: string, tables: DatasetInfo[]) => string | null;
  tableBadges: (table: DatasetInfo) => ReactNode;
} {
  const text = useText();
  const ticking = useNow(60_000);
  const now = fixedNow ?? ticking;
  const namespaceBadges = useCallback(
    (namespace: string, tables: DatasetInfo[]) => {
      const counts = namespaceFreshness(tables, lineageFor(namespace).intervalsMs, now);
      return namespaceFreshnessLabel(counts) ? <NamespaceFreshnessBadge counts={counts} /> : null;
    },
    [lineageFor, now],
  );
  const namespaceFreshnessText = useCallback(
    (namespace: string, tables: DatasetInfo[]) => {
      const label = namespaceFreshnessLabel(namespaceFreshness(tables, lineageFor(namespace).intervalsMs, now))?.label;
      return label ? text(label) : null;
    },
    [lineageFor, now, text],
  );
  const tableBadges = useCallback(
    (table: DatasetInfo) => {
      const intervals = lineageFor(table.namespace).intervalsMs;
      const state = freshness(table.updated_at, intervals, now);
      return state === 'unknown' ? null : <FreshnessBadge state={state} intervals={intervals} />;
    },
    [lineageFor, now],
  );
  return { namespaceBadges, namespaceFreshnessText, tableBadges };
}
