'use client';

/**
 * A namespace gallery takes a dropped CSV (owners and admins): `orders.csv` uploads to the
 * table `orders`, or creates it, through the write dialogs (`dropDialog`). Anyone else, or the
 * catalog of every namespace, gets its children as they are.
 */
import { useState, type DragEvent, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { msg } from '@/i18n/message';
import { toast } from '@/components/ui/toast';
import { cn } from '@/lib/utils';
import { useDatasetsStore } from '@/stores/datasets';
import { dropDialog, useCanWriteDatasets, useDatasetWrites } from '../lib/dataset-writes';

function carriesFiles(event: DragEvent): boolean {
  return Array.from(event.dataTransfer?.types ?? []).includes('Files');
}

export function DatasetsDropZone({ namespace, children }: { namespace: string | null; children: ReactNode }) {
  const t = useTranslations('datasets.drop');
  const canWrite = useCanWriteDatasets();
  const tables = useDatasetsStore((s) => s.datasets);
  const open = useDatasetWrites((s) => s.open);
  const [over, setOver] = useState(false);

  if (!canWrite || !namespace) return <>{children}</>;

  const onDrop = async (event: DragEvent<HTMLDivElement>) => {
    if (!carriesFiles(event)) return;
    event.preventDefault();
    setOver(false);
    const file = event.dataTransfer.files?.[0];
    if (!file) return;
    const dialog = dropDialog(file.name, await file.text(), namespace, tables);
    if (dialog) open(dialog);
    else toast.error(msg('datasets.drop.notATable'), msg('datasets.drop.notATableHint'));
  };

  return (
    <div
      className={cn('datasets-drop-zone', over && 'datasets-drop-zone-over')}
      data-testid="datasets-drop-zone"
      onDragOver={(event) => {
        if (!carriesFiles(event)) return;
        event.preventDefault();
        setOver(true);
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false);
      }}
      onDrop={(event) => void onDrop(event)}
      title={t('hint')}
    >
      {children}
    </div>
  );
}
