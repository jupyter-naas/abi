'use client';

/** The freshness badges of Datasets: neutral "Fresh", warning "Stale" / "N stale"; none when unknown. */
import { Badge } from '@/components/ui/badge';
import {
  formatInterval,
  namespaceFreshnessLabel,
  type Freshness,
  type NamespaceFreshness,
} from './dataset-freshness';

function scheduleNote(intervals: readonly number[]): string {
  return intervals.length > 0 ? `Its module's jobs run every ${formatInterval(Math.min(...intervals))} at most` : '';
}

/** A table's badge: "Fresh" or "Stale"; nothing when unknown. */
export function FreshnessBadge({ state, intervals = [] }: { state: Freshness; intervals?: readonly number[] }) {
  if (state === 'unknown') return null;
  const note = scheduleNote(intervals);
  return state === 'stale' ? (
    <Badge variant="warning" data-freshness="stale" title={`Not changed for over 2 runs of its schedule. ${note}`.trim()}>
      Stale
    </Badge>
  ) : (
    <Badge variant="neutral" data-freshness="fresh" title={`Changed within 2 runs of its schedule. ${note}`.trim()}>
      Fresh
    </Badge>
  );
}

/** A namespace's badge: "N stale", or "Fresh" when every table known is; nothing when none is known. */
export function NamespaceFreshnessBadge({ counts }: { counts: NamespaceFreshness }) {
  const label = namespaceFreshnessLabel(counts);
  if (!label) return null;
  return (
    <Badge
      variant={label.stale ? 'warning' : 'neutral'}
      data-freshness={label.stale ? 'stale' : 'fresh'}
      title={label.stale ? 'Tables not changed for over 2 runs of their schedule' : 'Every table changed within 2 runs of its schedule'}
    >
      {label.label}
    </Badge>
  );
}
