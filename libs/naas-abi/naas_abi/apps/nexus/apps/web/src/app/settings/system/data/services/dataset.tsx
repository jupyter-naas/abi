'use client';

import './dataset.css';

import { Database, KeyRound, Layers, Table2 } from 'lucide-react';
import { NAMESPACE_ICON, TableChips } from '@/components/datasets/dataset-cards';
import { DatasetSchemaList } from '@/components/datasets/dataset-schema';
import { formatCount } from '../data-model';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import { Badge } from '@/components/ui/badge';
import { CopyButton } from '@/components/ui/copy-button';
import { DataGrid } from '@/components/datasets/data-grid';
import { csvDropName, csvProblem } from '@/components/datasets/dataset-csv';
import { useTranslations } from 'next-intl';
import type { Text } from '@/i18n/message';
import { dm, navLabel, noun, Say } from '../data-text';
import type { ServiceView } from './types';

// Shared with a workspace's Datasets (`components/datasets/dataset-csv`).
export { csvProblem };

// Mirrors the dataset port's identifiers: a table, or namespace/table at the top level.
const TABLE_NAME = /^([A-Za-z][A-Za-z0-9_]*\/)?[A-Za-z][A-Za-z0-9_]*$/;
const SCHEMA_OPEN_UP_TO = 16;

interface TableView {
  columns: { name: string; type?: string }[];
  rows: unknown[][];
  total?: number | null;
  primary_key?: string[];
  partitions?: { column: string; transform: string }[];
}

function tableView(detail: ResourceDetail): TableView | null {
  const view = detail.view as (TableView & { type: string }) | null | undefined;
  return view && view.type === 'table' ? view : null;
}

function number(entry: ResourceEntry, key: string): number | null {
  const raw = entry.attributes[key];
  return raw === undefined ? null : Number(raw);
}

/** ``"a, b, +3 more"`` back into names and a remainder. */
export function splitNames(summary: string | undefined): { names: string[]; more: string | null } {
  if (!summary) return { names: [], more: null };
  const parts = summary.split(', ');
  const last = parts[parts.length - 1];
  if (last.startsWith('+')) return { names: parts.slice(0, -1), more: last };
  return { names: parts, more: null };
}

function PartitionBadge({ children }: { children: React.ReactNode }) {
  const t = useTranslations('settings.platform.system.data.services.dataset');
  return <Badge title={t('partitionedBy')}>{children}</Badge>;
}

function KeyBadge({ children }: { children: React.ReactNode }) {
  const t = useTranslations('settings.platform.system.data.services.dataset');
  return (
    <Badge mono title={t('primaryKey')}>
      {children}
    </Badge>
  );
}

function NamespaceCard({ entry }: { entry: ResourceEntry }) {
  const { names, more } = splitNames(entry.attributes.summary);
  return <TableChips names={names} more={more} />;
}

export function TablePreview({ detail }: { detail: ResourceDetail }) {
  const t = useTranslations('settings.platform.system.data.services.dataset');
  const tc = useTranslations('common');
  const view = tableView(detail);
  if (!view) return null;
  const [namespace, table] = detail.entry.id.split('/');
  const total = view.total ?? view.rows.length;
  const sql = `SELECT * FROM "${table}" LIMIT 100`;
  return (
    <div className="data-dataset-preview">
      <dl className="data-dataset-stats">
        <div>
          <dt>{t('rows')}</dt>
          <dd>{formatCount(total)}</dd>
        </div>
        <div>
          <dt>{tc('columns')}</dt>
          <dd>{view.columns.length}</dd>
        </div>
        <div>
          <dt>{tc('key')}</dt>
          <dd className="data-dataset-stat-text">{view.primary_key?.length ? view.primary_key.join(', ') : '—'}</dd>
        </div>
      </dl>
      <details className="data-dataset-schema" open={view.columns.length <= SCHEMA_OPEN_UP_TO}>
        <summary>
          {t('schema')} <span className="data-muted">· {t('columnCount', { count: view.columns.length })}</span>
        </summary>
        <DatasetSchemaList columns={view.columns.map((c) => ({ name: c.name, type: c.type ?? '' }))} primaryKey={view.primary_key} partitions={view.partitions} />
      </details>
      {total === 0 ? (
        <p className="data-muted">{t('noRows')}</p>
      ) : (
        <DataGrid columns={view.columns} rows={view.rows} total={view.total} />
      )}
      <div className="data-dataset-query">
        <span className="data-muted">
          {t.rich('queryIn', { namespace, code: (chunks) => <code className="data-mono">{chunks}</code> })}
        </span>
        <code className="data-mono">{sql}</code>
        <CopyButton value={sql} label={t('copySql')} />
      </div>
    </div>
  );
}

export const datasetView: ServiceView = {
  name: 'dataset',
  label: navLabel('datasets'),
  description: dm('services.dataset.description'),
  icon: Database,
  noun: noun('table'),
  nounFor: (entry) => (entry.kind === 'container' ? noun('namespace') : noun('table')),
  entryIcon: (entry) => (entry.kind === 'container' ? NAMESPACE_ICON : Table2),
  // Tables: the column count and names; namespaces show their tables on the card.
  summary: (entry) => {
    if (entry.kind === 'container') return entry.attributes.summary;
    const columns = number(entry, 'columns');
    if (columns === null) return entry.attributes.summary;
    return (
      <>
        <span className="data-dataset-cols">
          <Say text={dm('services.dataset.cols', { count: columns })} />
        </span>
        {entry.attributes.summary && <> · {entry.attributes.summary}</>}
      </>
    );
  },
  badges: (entry) =>
    entry.attributes.partitions ? (
      <PartitionBadge>
        <Layers size={10} aria-hidden="true" />
        {entry.attributes.partitions}
      </PartitionBadge>
    ) : null,
  level: (depth) =>
    depth === 0
      ? {
          noun: noun('namespace'),
          layout: 'cards',
          card: (entry) => <NamespaceCard entry={entry} />,
          columns: [
            {
              id: 'tables',
              label: dm('services.dataset.tables'),
              width: '80px',
              render: (e) => {
                const tables = number(e, 'tables');
                return <span className="data-num">{tables === null ? '—' : formatCount(tables)}</span>;
              },
            },
          ],
          emptyTitle: dm('services.dataset.namespacesEmptyTitle'),
          emptyText: dm('services.dataset.namespacesEmptyText'),
        }
      : {
          columns: [
            {
              id: 'rows',
              label: dm('services.dataset.rows'),
              width: '96px',
              align: 'end',
              render: (e) => {
                const rows = number(e, 'rows');
                return <span className="data-num data-dataset-rows">{rows === null ? '—' : formatCount(rows)}</span>;
              },
            },
            {
              id: 'key',
              label: dm('services.dataset.key'),
              width: 'minmax(0, 128px)',
              render: (e) =>
                e.attributes.primary_key ? (
                  <KeyBadge>
                    <KeyRound size={10} aria-hidden="true" />
                    {e.attributes.primary_key}
                  </KeyBadge>
                ) : (
                  <span className="data-muted">—</span>
                ),
            },
          ],
          emptyTitle: dm('services.dataset.tablesEmptyTitle'),
          emptyText: dm('services.dataset.tablesEmptyText'),
        },
  facts: (detail) => {
    const view = tableView(detail);
    const facts: { label: Text; value: React.ReactNode }[] = [];
    const rows = view?.total ?? number(detail.entry, 'rows');
    if (rows !== null && rows !== undefined) facts.push({ label: dm('services.dataset.rows'), value: formatCount(rows) });
    const columns = view?.columns.length ?? number(detail.entry, 'columns');
    if (columns !== null && columns !== undefined) facts.push({ label: dm('services.dataset.columns'), value: columns });
    if (detail.entry.attributes.primary_key) {
      facts.push({ label: dm('services.dataset.key'), value: detail.entry.attributes.primary_key });
    }
    if (detail.entry.attributes.partitions) {
      facts.push({ label: dm('services.dataset.partitions'), value: detail.entry.attributes.partitions });
    }
    return facts;
  },
  preview: (detail) => (tableView(detail) ? <TablePreview detail={detail} /> : null),
  createLabel: dm('services.dataset.create'),
  acceptsDrops: true,
  dropName: csvDropName,
  dropHint: dm('services.dataset.dropHint'),
  inspectorWidth: 640,
  editor: {
    language: () => 'plaintext',
    template: () => 'id,name,created\n1,First row,2026-10-02\n',
    validate: csvProblem,
    namePlaceholder: 'table_name',
    validateName: (name) =>
      TABLE_NAME.test(name.trim())
        ? null
        : dm('services.dataset.invalidName'),
    allowUpload: true,
  },
  deleteWarning: (entry) => {
    const rows = number(entry, 'rows');
    return rows === null
      ? dm('services.dataset.deleteWarningAll', { name: entry.name })
      : dm('services.dataset.deleteWarning', { name: entry.name, count: rows });
  },
};
