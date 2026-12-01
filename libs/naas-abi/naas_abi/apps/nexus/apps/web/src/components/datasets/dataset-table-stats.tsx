'use client';

import { Clock, Columns3, HardDrive, KeyRound, Rows3 } from 'lucide-react';
import { KpiCard } from '@/components/ui/kpi-card';
import { formatMo, formatRows } from './datasets-model';
import { formatUpdated, type TableStats } from './dataset-table-model';
import './dataset-table.css';

/** Rows · Columns · Key · Updated · Volume of one table; "—" for what nobody knows. */
export function DatasetTableStats({ stats, now }: { stats: TableStats; now?: number }) {
  const updated = stats.updatedAt ? Date.parse(stats.updatedAt) : Number.NaN;
  return (
    <div className="dataset-table-stats" aria-label="Table figures">
      <KpiCard label="Rows" value={formatRows(stats.rows)} icon={Rows3} hint={stats.rows === null ? 'Not counted' : undefined} />
      <KpiCard label="Columns" value={formatRows(stats.columns)} icon={Columns3} />
      <KpiCard
        label="Key"
        value={stats.primaryKey.length > 0 ? stats.primaryKey.join(', ') : '—'}
        icon={KeyRound}
        hint={stats.primaryKey.length > 0 ? undefined : 'No primary key'}
      />
      <KpiCard
        label="Updated"
        value={formatUpdated(stats.updatedAt, now)}
        icon={Clock}
        hint={Number.isNaN(updated) ? 'Not known' : new Date(updated).toLocaleString('en-GB')}
      />
      <KpiCard
        label="Volume"
        value={formatMo(stats.sizeBytes)}
        icon={HardDrive}
        hint={stats.sizeBytes === null ? 'Not measured' : undefined}
      />
    </div>
  );
}
