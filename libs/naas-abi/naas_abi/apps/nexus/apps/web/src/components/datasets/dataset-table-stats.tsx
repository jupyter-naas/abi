'use client';

import { KpiCard } from '@/components/ui/kpi-card';
import { useOrgTimeZone } from '@/app/settings/system/orchestrations/time-zone';
import { FreshnessBadge } from './dataset-freshness-badge';
import type { Freshness } from './dataset-freshness';
import { VOLUME_NOTE, formatMo, formatRows } from './datasets-model';
import { formatAbsolute, formatUpdated, type TableStats } from './dataset-table-model';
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
  const timeZone = useOrgTimeZone();
  const absolute = formatAbsolute(stats.updatedAt, timeZone);
  return (
    <div className="dataset-table-stats" aria-label="Table figures">
      <KpiCard className="dataset-table-stat" label="Rows" value={formatRows(stats.rows)} hint={stats.rows === null ? 'Not counted' : undefined} />
      <KpiCard className="dataset-table-stat" label="Columns" value={formatRows(stats.columns)} />
      <KpiCard
        className="dataset-table-stat"
        label="Key"
        value={stats.primaryKey.length > 0 ? stats.primaryKey.join(', ') : '—'}
        hint={stats.primaryKey.length > 0 ? undefined : 'No primary key'}
      />
      <KpiCard
        className="dataset-table-stat"
        label="Updated"
        value={formatUpdated(stats.updatedAt, now, timeZone)}
        hint={
          <span className="dataset-table-updated" data-updated="" title={absolute || undefined}>
            <FreshnessBadge state={freshness} intervals={intervals} />
            <span>{absolute || 'Not known'}</span>
          </span>
        }
      />
      <KpiCard
        className="dataset-table-stat"
        label="Volume"
        value={formatMo(stats.sizeBytes)}
        hint={
          <span data-volume-note="" title={VOLUME_NOTE}>
            {stats.sizeBytes === null ? 'Not measured' : VOLUME_NOTE}
          </span>
        }
      />
    </div>
  );
}
