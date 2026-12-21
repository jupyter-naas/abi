'use client';

import { AlertCircle, KeyRound, Link2, Lock } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { authFetch } from '@/stores/auth';
import { readApiError } from '../lib/page-helpers';

/** One column, as `GET /api/admin/tables/{name}/schema` returns it. */
export interface TableColumn {
  name: string;
  type: string;
  nullable: boolean;
  default: string | null;
  primary_key: boolean;
  references: string | null;
  redacted: boolean;
}

export type SchemaState =
  | { status: 'loading' }
  | { status: 'error'; message: Text }
  | { status: 'ready'; columns: TableColumn[] };

/** Loads a table's columns; never throws (errors come back as an error state). */
export async function fetchTableSchema(name: string): Promise<SchemaState> {
  const fallback = msg('settings.platform.tables.schema.loadFailed', { name });
  try {
    const res = await authFetch(`/api/admin/tables/${encodeURIComponent(name)}/schema`);
    if (!res.ok) return { status: 'error', message: await readApiError(res, fallback) };
    const data: { columns: TableColumn[] } = await res.json();
    return { status: 'ready', columns: data.columns };
  } catch {
    return { status: 'error', message: fallback };
  }
}

/** Columns of a table: type, nullable, default, primary and foreign keys, masked. */
export function SchemaTable({ state }: { state: SchemaState | undefined }) {
  const t = useTranslations('settings.platform.tables.schema');
  const tc = useTranslations('common');
  const text = useText();
  if (!state || state.status === 'loading') {
    return <div className="org-settings-loading">{t('loading')}</div>;
  }
  if (state.status === 'error') {
    return (
      <div className="org-settings-users-alert" role="alert">
        <AlertCircle size={16} />
        <span>{text(state.message)}</span>
      </div>
    );
  }
  return (
    <table className="org-settings-users-table platform-schema-table">
      <thead>
        <tr>
          <th>{t('columns.column')}</th>
          <th>{t('columns.type')}</th>
          <th>{t('columns.nullable')}</th>
          <th>{t('columns.default')}</th>
          <th>{t('columns.keys')}</th>
        </tr>
      </thead>
      <tbody>
        {state.columns.map((column) => (
          <tr key={column.name}>
            <td>
              <span className="platform-schema-column">
                {column.name}
                {column.redacted && (
                  <span className="platform-schema-tag" title={t('maskedTitle')}>
                    <Lock size={11} />
                    {t('masked')}
                  </span>
                )}
              </span>
            </td>
            <td>{column.type}</td>
            <td>{column.nullable ? tc('yes') : tc('no')}</td>
            <td title={column.default ?? undefined}>{column.default ?? ''}</td>
            <td>
              <span className="platform-schema-keys">
                {column.primary_key && (
                  <span className="platform-schema-tag">
                    <KeyRound size={11} />
                    {t('primary')}
                  </span>
                )}
                {column.references && (
                  <span className="platform-schema-tag">
                    <Link2 size={11} />
                    {column.references}
                  </span>
                )}
              </span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
