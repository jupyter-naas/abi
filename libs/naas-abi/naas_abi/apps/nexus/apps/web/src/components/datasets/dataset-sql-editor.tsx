'use client';

/**
 * The SQL tab: read-only SQL in the table's namespace, ⌘↵ / Ctrl↵ or Run, the results in the
 * grid. Free SQL runs in a workspace only: on Platform the query is shown to copy, not run.
 */
import { useEffect, useRef, useState } from 'react';
import { Check, Copy, Play } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { DataGrid } from './data-grid';
import { datasetsErrorText, type DatasetsApi } from './datasets-api';
import { defaultSql, resultGrid } from './dataset-table-model';
import type { DatasetColumn, DatasetQueryResult } from './datasets-types';
import './dataset-table.css';

/** A copy button: "Copy SQL", then "Copied" for a moment. */
function CopySql({ value }: { value: string }) {
  const t = useTranslations('datasets.sql');
  const tc = useTranslations('common');
  const [done, setDone] = useState(false);
  useEffect(() => {
    if (!done) return;
    const timer = window.setTimeout(() => setDone(false), 1400);
    return () => window.clearTimeout(timer);
  }, [done]);
  return (
    <Button
      variant="secondary"
      size="sm"
      disabled={!value.trim()}
      onClick={() => void navigator.clipboard?.writeText(value).then(() => setDone(true))}
    >
      {done ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
      {done ? tc('copied') : t('copy')}
    </Button>
  );
}

export function DatasetSqlEditor({
  api,
  namespace,
  name,
  schema = [],
  snapshotId = null,
}: {
  api: DatasetsApi;
  namespace: string;
  name: string;
  /** The table's columns, to type the results' headers. */
  schema?: readonly DatasetColumn[];
  /** Time travel: the query reads the namespace as of this snapshot. */
  snapshotId?: number | null;
}) {
  const t = useTranslations('datasets.sql');
  const text = useText();
  const canRun = api.scope === 'workspace';
  const [sql, setSql] = useState(() => defaultSql(name));
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<DatasetQueryResult | null>(null);
  const [error, setError] = useState<Text | null>(null);
  // The last run wins: an older answer arriving late is dropped.
  const runs = useRef(0);

  useEffect(() => {
    runs.current += 1;
    setSql(defaultSql(name));
    setResult(null);
    setError(null);
    setRunning(false);
  }, [namespace, name]);

  const run = async () => {
    if (!canRun || !sql.trim()) return;
    const id = ++runs.current;
    setRunning(true);
    setError(null);
    try {
      const answer = await api.query(namespace, sql, { snapshotId });
      if (id === runs.current) setResult(answer);
    } catch (failure) {
      if (id === runs.current) {
        setResult(null);
        setError(datasetsErrorText(failure, msg('datasets.sql.failed')));
      }
    } finally {
      if (id === runs.current) setRunning(false);
    }
  };

  const grid = result ? resultGrid(result, schema) : null;

  return (
    <div className="dataset-table-panel">
      {canRun ? null : (
        <Notice>{t('platformNotice')}</Notice>
      )}
      <textarea
        className="dataset-table-sql"
        aria-label="SQL"
        dir="ltr"
        value={sql}
        readOnly={!canRun}
        onChange={(event) => setSql(event.target.value)}
        onKeyDown={(event) => {
          if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
            event.preventDefault();
            void run();
          }
        }}
        spellCheck={false}
        rows={6}
      />
      <div className="dataset-table-bar">
        {canRun ? (
          <Button size="sm" onClick={() => void run()} disabled={running || !sql.trim()}>
            {running ? <Spinner size={14} /> : <Play size={14} aria-hidden="true" />}
            {running ? t('running') : t('run')}
          </Button>
        ) : null}
        <CopySql value={sql} />
        <span className="dataset-table-hint">
          {t.rich(canRun ? 'runsInReadOnly' : 'runsIn', { namespace, code: (chunks) => <code dir="ltr">{chunks}</code> })}
        </span>
      </div>
      {error ? <Notice tone="error">{text(error)}</Notice> : null}
      {result?.truncated ? (
        <Notice tone="warning">
          {t('truncated', { count: result.rows.length })}
        </Notice>
      ) : null}
      {grid ? (
        grid.columns.length > 0 ? (
          <DataGrid columns={grid.columns} rows={grid.rows} />
        ) : (
          <p className="text-sm text-muted-foreground">{t('noColumns')}</p>
        )
      ) : null}
    </div>
  );
}
