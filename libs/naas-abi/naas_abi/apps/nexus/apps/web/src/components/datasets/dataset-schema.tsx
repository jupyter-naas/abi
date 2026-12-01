'use client';

/** A table's columns: name, type badge, key and partition markers (the table page and the data browser). */
import { KeyRound, Layers } from 'lucide-react';
import type { DatasetColumn, DatasetPartition } from './datasets-types';
import './dataset-table.css';

export function DatasetSchemaList({
  columns,
  primaryKey = [],
  partitions = [],
}: {
  columns: readonly DatasetColumn[];
  primaryKey?: readonly string[];
  partitions?: readonly DatasetPartition[];
}) {
  const keys = new Set(primaryKey);
  const parts = new Map(partitions.map((p) => [p.column, p.transform]));
  return (
    <ul className="datasets-schema" aria-label="Columns">
      {columns.map((c) => {
        const transform = parts.get(c.name);
        return (
          <li key={c.name} className="datasets-schema-column">
            <span className="datasets-schema-name">{c.name}</span>
            {c.type && <span className={`datasets-schema-type datasets-schema-type-${c.type.toLowerCase()}`}>{c.type}</span>}
            {keys.has(c.name) && (
              <span className="datasets-schema-marker" title="Primary key (advisory, used to match upserts)">
                <KeyRound size={11} aria-hidden="true" /> key
              </span>
            )}
            {transform !== undefined && (
              <span className="datasets-schema-marker" title="Partition column">
                <Layers size={11} aria-hidden="true" />
                {transform === 'identity' ? 'partition' : `by ${transform}`}
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}
