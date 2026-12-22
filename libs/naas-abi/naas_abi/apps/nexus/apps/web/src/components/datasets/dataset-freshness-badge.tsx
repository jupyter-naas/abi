'use client';

/** The freshness badges of Datasets: neutral "Fresh", warning "Stale" / "N stale"; none when unknown. */
import { useFormatter, useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/badge';
import { useText } from '@/i18n/message';
import {
  formatInterval,
  namespaceFreshnessLabel,
  type Freshness,
  type NamespaceFreshness,
} from './dataset-freshness';

/** A table's badge: "Fresh" or "Stale"; nothing when unknown. */
export function FreshnessBadge({ state, intervals = [] }: { state: Freshness; intervals?: readonly number[] }) {
  const t = useTranslations('datasets.freshness');
  const format = useFormatter();
  if (state === 'unknown') return null;
  const note = intervals.length > 0 ? t('scheduleNote', { interval: formatInterval(format, Math.min(...intervals)) }) : '';
  return state === 'stale' ? (
    <Badge variant="warning" data-freshness="stale" title={`${t('staleHint')} ${note}`.trim()}>
      {t('stale')}
    </Badge>
  ) : (
    <Badge variant="neutral" data-freshness="fresh" title={`${t('freshHint')} ${note}`.trim()}>
      {t('fresh')}
    </Badge>
  );
}

/** A namespace's badge: "N stale", or "Fresh" when every table known is; nothing when none is known. */
export function NamespaceFreshnessBadge({ counts }: { counts: NamespaceFreshness }) {
  const t = useTranslations('datasets.freshness');
  const text = useText();
  const label = namespaceFreshnessLabel(counts);
  if (!label) return null;
  return (
    <Badge
      variant={label.stale ? 'warning' : 'neutral'}
      data-freshness={label.stale ? 'stale' : 'fresh'}
      title={label.stale ? t('namespaceStaleHint') : t('namespaceFreshHint')}
    >
      {text(label.label)}
    </Badge>
  );
}
