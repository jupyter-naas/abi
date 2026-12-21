'use client';

import type { KeyboardEvent, ReactNode } from 'react';
import { Folder, KeyRound, Layers, Table2 } from 'lucide-react';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { useOrgTimeZone } from '@/app/settings/system/orchestrations/time-zone';
import { formatAbsolute } from './dataset-table-model';
import { namespaceAbout, namespaceDescription, namespaceIdUnderLabel, tableChips, tableSubtitle } from './datasets-model';
import type { DatasetInfo, DatasetPartition } from './datasets-types';
import './datasets.css';

/** The icons of Datasets: the feature is `Database`, a namespace a `Folder`, a table a `Table2`. */
export const NAMESPACE_ICON = Folder;
export const TABLE_ICON = Table2;

function opener(onOpen?: () => void) {
  if (!onOpen) return {};
  return {
    role: 'button',
    tabIndex: 0,
    onClick: onOpen,
    onKeyDown: (event: KeyboardEvent<HTMLDivElement>) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        onOpen();
      }
    },
  };
}

/** A namespace's tables as chips: the first names, then "+N more". */
export function TableChips({ names, more }: { names: string[]; more?: string | null }) {
  if (names.length === 0 && !more) return null;
  return (
    <div className="datasets-chips">
      {names.map((name) => (
        <span key={name} className="datasets-chip">
          <Table2 size={11} aria-hidden="true" />
          {name}
        </span>
      ))}
      {more ? <span className="datasets-chip datasets-chip--more">{more}</span> : null}
    </div>
  );
}

/** "day" or "day (month)": a partition as the badges show it. */
export function partitionLabel(partition: DatasetPartition): string {
  return partition.transform === 'identity' ? partition.column : `${partition.column} (${partition.transform})`;
}

/**
 * A namespace: Folder, its name, "N tables · X rows", badges (the module, freshness: #1687,
 * #1688 pass them in `badges`) and chips of its tables. A click opens its gallery.
 */
export function NamespaceCard({
  namespace,
  tables,
  badges,
  onOpen,
  maxChips = 6,
}: {
  namespace: string;
  tables: DatasetInfo[];
  badges?: ReactNode;
  onOpen?: () => void;
  maxChips?: number;
}) {
  const chips = tableChips(
    tables.map((t) => t.name),
    maxChips,
  );
  return (
    <DataCard
      icon={NAMESPACE_ICON}
      title={namespaceAbout(tables).label ?? namespace}
      titleHint={namespace}
      subtitle={namespaceIdUnderLabel(namespace, tables)}
      badges={badges}
      data-namespace={namespace}
      aria-label={`Open ${namespace}`}
      {...opener(onOpen)}
    >
      <p className="datasets-card-subtitle">{namespaceDescription(tables)}</p>
      <TableChips names={chips.names} more={chips.more} />
    </DataCard>
  );
}

/**
 * A table: Table2, its name, "X rows · N cols · updated 2 h ago" (the date in the
 * organization's timezone in its tooltip), its key and partition badges and any others
 * (`badges`: freshness, #1687). A click opens the table's page.
 */
export function TableCard({
  table,
  badges,
  onOpen,
  now,
}: {
  table: DatasetInfo;
  badges?: ReactNode;
  onOpen?: () => void;
  /** The time "updated … ago" is counted from; now by default. */
  now?: number;
}) {
  const timeZone = useOrgTimeZone();
  const updated = formatAbsolute(table.updated_at, timeZone);
  const key = table.primary_key.length > 0;
  const partitioned = table.partitions.length > 0;
  return (
    <DataCard
      icon={TABLE_ICON}
      title={table.name}
      titleHint={`${table.namespace}.${table.name}`}
      data-table={`${table.namespace}.${table.name}`}
      aria-label={`Open ${table.namespace}.${table.name}`}
      badges={
        key || partitioned || badges ? (
          <>
            {key ? (
              <Badge mono title="Primary key">
                <KeyRound size={10} aria-hidden="true" />
                {table.primary_key.join(', ')}
              </Badge>
            ) : null}
            {partitioned ? (
              <Badge title="Partitioned by">
                <Layers size={10} aria-hidden="true" />
                {table.partitions.map(partitionLabel).join(', ')}
              </Badge>
            ) : null}
            {badges}
          </>
        ) : undefined
      }
      {...opener(onOpen)}
    >
      <p className="datasets-card-subtitle" title={updated ? `Updated ${updated}` : undefined}>
        {tableSubtitle(table, now, timeZone)}
      </p>
    </DataCard>
  );
}
