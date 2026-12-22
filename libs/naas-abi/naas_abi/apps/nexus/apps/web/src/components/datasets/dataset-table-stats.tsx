'use client';

import { useTranslations } from 'next-intl';
import { KpiCard } from '@/components/ui/kpi-card';
import { useOrgTimeZone } from '@/app/settings/system/orchestrations/time-zone';
import { FreshnessBadge } from './dataset-freshness-badge';
import type { Freshness } from './dataset-freshness';
import { formatAbsolute, formatMo, formatRows, formatUpdated, useDatasetsFormat } from './datasets-format';
import type { TableStats } from './dataset-table-model';
import './dataset-table.css';

/**
 * Rows · Columns · Key · Updated · Volume of one table; "—" for what nobody knows. Updated is
 * relative, the date in the organization's timezone under it (and in its tooltip), with the
 * table's freshness badge when its module has a schedule.
 */
export function DatasetTableStats({
  stats,
  now,
  freshness = 'unknown',
  intervals,
}: {
  stats: TableStats;
  now?: number;
  freshness?: Freshness;
  /** The schedule intervals behind `freshness` (its badge's tooltip). */
  intervals?: readonly number[];
}) {
  const t = useTranslations('datasets.stats');
  const format = useDatasetsFormat();
  const timeZone = useOrgTimeZone();
  const absolute = formatAbsolute(format, stats.updatedAt, timeZone);
  const volumeNote = t('volumeNote');
  return (
    <div className="dataset-table-stats" aria-label={t('label')}>
      <KpiCard className="dataset-table-stat" label={t('rows')} value={formatRows(format, stats.rows)} hint={stats.rows === null ? t('notCounted') : undefined} />
      <KpiCard className="dataset-table-stat" label={t('columns')} value={formatRows(format, stats.columns)} />
      <KpiCard
        className="dataset-table-stat"
        label={t('key')}
        value={stats.primaryKey.length > 0 ? stats.primaryKey.join(', ') : '—'}
        hint={stats.primaryKey.length > 0 ? undefined : t('noPrimaryKey')}
      />
      <KpiCard
        className="dataset-table-stat"
        label={t('updated')}
        value={formatUpdated(format, stats.updatedAt, now, timeZone)}
        hint={
          <span className="dataset-table-updated" data-updated="" title={absolute || undefined}>
            <FreshnessBadge state={freshness} intervals={intervals} />
            <span>{absolute || t('notKnown')}</span>
          </span>
        }
      />
      <KpiCard
        className="dataset-table-stat"
        label={t('volume')}
        value={formatMo(format, stats.sizeBytes)}
        hint={
          <span data-volume-note="" title={volumeNote}>
            {stats.sizeBytes === null ? t('notMeasured') : volumeNote}
          </span>
        }
      />
    </div>
  );
}
