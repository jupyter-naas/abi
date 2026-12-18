'use client';

/**
 * The table page's History tab (#1687): the snapshots that changed the table, newest first,
 * each opening the data as it was then (`?snapshot=`, time travel). Both pages add it with
 * `useHistoryTab`; a scope without history (Platform's resources API: 501) has no tab.
 */
import { useEffect, useMemo, useState } from 'react';
import { History } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useOrgTimeZone } from '@/app/settings/system/orchestrations/time-zone';
import type { DatasetsApi } from './datasets-api';
import type { DatasetTableTab } from './dataset-table-page';
import { formatAbsolute, formatUpdated, historyRows, historyUpdatedAt } from './dataset-table-model';
import type { DatasetSnapshot } from './datasets-types';
import './dataset-table.css';

export interface DatasetHistory {
  /** Oldest first, as the API gives them; null while loading or when it failed. */
  snapshots: DatasetSnapshot[] | null;
  loading: boolean;
  error: string | null;
  /** The scope keeps no history (501): no tab. */
  unsupported: boolean;
}

/** A table's history, read once per table. */
export function useDatasetHistory(api: DatasetsApi, namespace: string, name: string): DatasetHistory {
  const [state, setState] = useState<DatasetHistory>({ snapshots: null, loading: true, error: null, unsupported: false });
  useEffect(() => {
    const controller = new AbortController();
    setState({ snapshots: null, loading: true, error: null, unsupported: false });
    api
      .history(namespace, name, controller.signal)
      .then((snapshots) => {
        if (!controller.signal.aborted) setState({ snapshots, loading: false, error: null, unsupported: false });
      })
      .catch((failure: unknown) => {
        if (controller.signal.aborted) return;
        const status = (failure as { status?: unknown })?.status;
        setState({
          snapshots: null,
          loading: false,
          error: failure instanceof Error ? failure.message : 'Failed to load the history',
          unsupported: status === 501,
        });
      });
    return () => controller.abort();
  }, [api, namespace, name]);
  return state;
}

export function DatasetHistoryList({
  history,
  snapshotId,
  onOpenSnapshot,
  now,
}: {
  history: DatasetHistory;
  /** The snapshot the page reads (`?snapshot=`), null for the latest. */
  snapshotId: number | null;
  onOpenSnapshot: (snapshotId: number | null) => void;
  now?: number;
}) {
  const timeZone = useOrgTimeZone();
  if (history.loading) return <Loading label="Loading the history…" />;
  if (history.error) return <Notice tone="error">{history.error}</Notice>;
  const rows = historyRows(history.snapshots ?? []);
  if (rows.length === 0)
    return <EmptyState framed icon={<History size={20} />} title="No history yet" description="No snapshot changed this table." />;
  return (
    <ol className="dataset-history" aria-label="Snapshots">
      {rows.map((row) => {
        const current = snapshotId === null ? row.latest : snapshotId === row.snapshot_id;
        const absolute = formatAbsolute(row.created_at, timeZone);
        return (
          <li
            key={row.snapshot_id}
            className="dataset-history-row"
            data-snapshot={row.snapshot_id}
            data-current={current ? '' : undefined}
            aria-current={current ? 'true' : undefined}
          >
            <span className="dataset-history-id">Snapshot {row.snapshot_id}</span>
            {row.latest ? <Badge>Latest</Badge> : null}
            {current ? <Badge variant="primary">Viewing</Badge> : null}
            <time className="dataset-history-date" dateTime={row.created_at} title={absolute}>
              {absolute || '—'}
              <span className="dataset-history-ago"> · {formatUpdated(row.created_at, now, timeZone)}</span>
            </time>
            <Button
              variant="secondary"
              size="sm"
              className="dataset-history-open"
              disabled={current}
              onClick={() => onOpenSnapshot(row.latest ? null : row.snapshot_id)}
            >
              View data as of this snapshot
            </Button>
          </li>
        );
      })}
    </ol>
  );
}

/**
 * The History tab of a table (null where the scope has no history) and the table's last
 * change by it (for the stat strip when the list has none).
 */
export function useHistoryTab(
  api: DatasetsApi,
  namespace: string,
  name: string,
): { tab: DatasetTableTab | null; updatedAt: string | null; history: DatasetHistory } {
  const history = useDatasetHistory(api, namespace, name);
  const tab = useMemo<DatasetTableTab | null>(
    () =>
      history.unsupported
        ? null
        : {
            id: 'history',
            label: 'History',
            icon: <History size={14} aria-hidden="true" />,
            count: history.snapshots ? history.snapshots.length : undefined,
            render: (ctx) => (
              <DatasetHistoryList history={history} snapshotId={ctx.snapshotId} onOpenSnapshot={ctx.openSnapshot} />
            ),
          },
    [history],
  );
  return { tab, updatedAt: historyUpdatedAt(history.snapshots), history };
}
