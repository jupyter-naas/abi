'use client';

import { Folder, HardDrive, Rows3, Table2 } from 'lucide-react';
import { KpiCard } from '@/components/ui/kpi-card';
import { formatMo, formatRows, type DatasetsTotals } from './datasets-model';
import './datasets.css';

/** Namespaces · Tables · Rows · Volume over the tables given (the filtered ones). */
export function DatasetsKpis({ totals }: { totals: DatasetsTotals }) {
  return (
    <div className="datasets-kpis" aria-label="Datasets figures">
      <KpiCard label="Namespaces" value={formatRows(totals.namespaces)} icon={Folder} />
      <KpiCard label="Tables" value={formatRows(totals.tables)} icon={Table2} />
      <KpiCard
        label="Rows"
        value={formatRows(totals.rows)}
        icon={Rows3}
        hint={totals.rows === null ? (totals.tables > 0 ? 'Not counted' : undefined) : totals.rowsPartial ? 'Some tables not counted' : undefined}
      />
      <KpiCard
        label="Volume"
        value={formatMo(totals.sizeBytes)}
        icon={HardDrive}
        hint={totals.sizeBytes === null ? (totals.tables > 0 ? 'Not measured' : undefined) : totals.sizePartial ? 'Some tables not measured' : undefined}
      />
    </div>
  );
}
