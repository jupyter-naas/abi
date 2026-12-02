'use client';

import { Folder, HardDrive, Rows3, Table2 } from 'lucide-react';
import { KpiCard } from '@/components/ui/kpi-card';
import { VOLUME_NOTE, formatMo, formatRows, type DatasetsTotals } from './datasets-model';
import './datasets.css';

/** Namespaces · Tables · Rows · Volume over the tables given (the filtered ones). Volume is in
 *  decimal Mo, from `size_bytes`; its hint says what it leaves out (`VOLUME_NOTE`). While the
 *  rows are `counting`, Rows sums the namespaces counted so far and says so. */
export function DatasetsKpis({ totals, counting = false }: { totals: DatasetsTotals; counting?: boolean }) {
  return (
    <div className="datasets-kpis" aria-label="Datasets figures">
      <KpiCard label="Namespaces" value={formatRows(totals.namespaces)} icon={Folder} />
      <KpiCard label="Tables" value={formatRows(totals.tables)} icon={Table2} />
      <KpiCard
        label="Rows"
        value={formatRows(totals.rows)}
        icon={Rows3}
        hint={
          counting && totals.tables > 0
            ? 'Counting…'
            : totals.rows === null
              ? totals.tables > 0
                ? 'Not counted'
                : undefined
              : totals.rowsPartial
                ? 'Some tables not counted'
                : undefined
        }
      />
      <KpiCard
        label="Volume"
        value={formatMo(totals.sizeBytes)}
        icon={HardDrive}
        hint={
          <span data-volume-note="" title={VOLUME_NOTE}>
            {totals.sizeBytes === null
              ? totals.tables > 0
                ? 'Not measured'
                : VOLUME_NOTE
              : totals.sizePartial
                ? 'Some tables not measured'
                : VOLUME_NOTE}
          </span>
        }
      />
    </div>
  );
}
