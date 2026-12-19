'use client';

/**
 * Platform Settings › Knowledge graph › Snapshots: the triple store's snapshots in
 * object storage (date, graphs, size, status), "Snapshot now", and a restore:
 *
 * - one graph: pick it, then type the snapshot id to confirm (the graph is cleared,
 *   then reloaded);
 * - everything: a first confirmation that every graph of the snapshot is replaced,
 *   then the snapshot id typed (double confirmation).
 *
 * Both run as Orchestrations jobs; the list shows the latest runs.
 */
import { useCallback, useEffect, useId, useState } from 'react';
import { Camera, History, RotateCcw } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Field } from '@/components/ui/field';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { formatBytes, formatCount } from '../data-model';
import {
  loadSnapshots,
  restoreSnapshot,
  takeSnapshot,
  type RestoreTarget,
  type Snapshot,
  type SnapshotStatus,
  type SnapshotsView,
} from './knowledge-graph-snapshots-api';

const STATUS: Record<SnapshotStatus, { label: string; variant: 'success' | 'info' | 'destructive' | 'warning' }> = {
  complete: { label: 'Complete', variant: 'success' },
  running: { label: 'Running', variant: 'info' },
  failed: { label: 'Failed', variant: 'destructive' },
  incomplete: { label: 'Incomplete', variant: 'warning' },
};

const RUN_LABEL: Record<string, string> = {
  triple_store_snapshot: 'Snapshot',
  triple_store_restore: 'Restore',
};

/** `20261202T010000Z` → a local date and time. */
export function snapshotDate(snapshot: Pick<Snapshot, 'id' | 'created_at'>): string {
  const match = /^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z/.exec(snapshot.id);
  const iso = snapshot.created_at || (match ? `${match[1]}-${match[2]}-${match[3]}T${match[4]}:${match[5]}:${match[6]}Z` : '');
  const date = iso ? new Date(iso) : null;
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleString() : snapshot.id;
}

type Step =
  | { kind: 'pick'; snapshot: Snapshot }
  | { kind: 'confirm-graph'; snapshot: Snapshot; graph: string }
  | { kind: 'warn-all'; snapshot: Snapshot }
  | { kind: 'confirm-all'; snapshot: Snapshot };

function RestorePicker({
  snapshot,
  onCancel,
  onGraph,
  onAll,
}: {
  snapshot: Snapshot;
  onCancel: () => void;
  onGraph: (graph: string) => void;
  onAll: () => void;
}) {
  const selectId = useId();
  const [mode, setMode] = useState<'graph' | 'all'>('graph');
  const [graph, setGraph] = useState(snapshot.graphs[0]?.iri ?? '');
  const next = () => (mode === 'all' ? onAll() : graph ? onGraph(graph) : undefined);
  return (
    <Dialog
      open
      title="Restore from snapshot"
      description={`Snapshot of ${snapshotDate(snapshot)}`}
      onClose={onCancel}
      onSubmit={next}
      className="kg-snapshot-restore"
      footer={
        <>
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
          <Button onClick={next} disabled={mode === 'graph' && !graph}>
            Continue
          </Button>
        </>
      }
    >
      <fieldset className="flex flex-col gap-2">
        <label className="flex items-center gap-2">
          <input type="radio" name="restore-mode" value="graph" checked={mode === 'graph'} onChange={() => setMode('graph')} />
          One graph
        </label>
        {mode === 'graph' ? (
          <Field label="Graph" htmlFor={selectId}>
            <select
              id={selectId}
              className="h-9 w-full rounded-md border border-border bg-background px-2 text-sm"
              value={graph}
              onChange={(e) => setGraph(e.target.value)}
            >
              {snapshot.graphs.map((g) => (
                <option key={g.iri} value={g.iri}>
                  {g.iri} ({formatCount(g.triples)} triples)
                </option>
              ))}
            </select>
          </Field>
        ) : null}
        <label className="flex items-center gap-2">
          <input type="radio" name="restore-mode" value="all" checked={mode === 'all'} onChange={() => setMode('all')} />
          Everything ({snapshot.graph_count} graphs)
        </label>
      </fieldset>
    </Dialog>
  );
}

export function KnowledgeGraphSnapshots() {
  const [view, setView] = useState<SnapshotsView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [step, setStep] = useState<Step | null>(null);
  const [busy, setBusy] = useState(false);
  const [restoreError, setRestoreError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    const answer = await loadSnapshots();
    if (answer.ok) {
      setView(answer.data);
      setError(null);
    } else {
      setError(answer.reason);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const snapshotNow = async () => {
    setStarting(true);
    setMessage(null);
    const answer = await takeSnapshot();
    setStarting(false);
    if (answer.ok) {
      setMessage(`Snapshot started (run ${answer.data.run_id}). It appears below when it finishes.`);
      void reload();
    } else {
      setError(answer.reason);
    }
  };

  const close = () => {
    setStep(null);
    setRestoreError(null);
  };

  const restore = async (snapshot: Snapshot, target: RestoreTarget) => {
    setBusy(true);
    setRestoreError(null);
    const answer = await restoreSnapshot(snapshot.id, target);
    setBusy(false);
    if (!answer.ok) {
      setRestoreError(answer.reason);
      return;
    }
    close();
    setMessage(`Restore started (run ${answer.data.run_id}).`);
    void reload();
  };

  const canAct = Boolean(view?.available && view.supported && view.jobs_available);
  const unavailable = !view
    ? null
    : !view.available
      ? 'Snapshots are off: they need object storage and services.triple_store.snapshots.enabled.'
      : !view.supported
        ? 'This triple store keeps no named graphs it can clear one by one: snapshots are not available.'
        : !view.jobs_available
          ? 'The job host is unavailable: snapshots run as Orchestrations jobs.'
          : null;

  return (
    <section className="kg-snapshots mt-8 flex flex-col gap-3" aria-labelledby="kg-snapshots-title">
      {/* As the kit's PageHeader: the actions wrap under the text rather than squeeze it. */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-[1_1_20rem]">
          <h3 id="kg-snapshots-title" className="flex items-center gap-2 text-base font-semibold">
            <History size={16} aria-hidden="true" />
            Snapshots
          </h3>
          <p className="text-sm text-muted-foreground">
            Every named graph, written to object storage
            {view?.schedule ? ` on schedule ${view.schedule}${view.time_zone ? ` (${view.time_zone})` : ''}` : ''}
            {view?.retention ? `; the ${view.retention} newest are kept` : ''}.
          </p>
        </div>
        <Button size="sm" onClick={snapshotNow} disabled={!canAct || starting} data-action="snapshot-now">
          {starting ? <Spinner size={14} /> : <Camera size={14} aria-hidden="true" />}
          Snapshot now
        </Button>
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {unavailable ? <Notice tone="warning">{unavailable}</Notice> : null}
      {message ? <Notice tone="success">{message}</Notice> : null}
      {view && view.snapshots.length === 0 && !unavailable ? (
        <p className="text-sm text-muted-foreground">No snapshot yet.</p>
      ) : null}
      {view && view.snapshots.length > 0 ? (
        <table className="kg-snapshots-table w-full text-sm">
          <thead>
            <tr className="text-left text-muted-foreground">
              <th className="py-1 font-medium">Date</th>
              <th className="py-1 font-medium">Graphs</th>
              <th className="py-1 font-medium">Triples</th>
              <th className="py-1 font-medium">Size</th>
              <th className="py-1 font-medium">Status</th>
              <th className="py-1" aria-label="Actions" />
            </tr>
          </thead>
          <tbody>
            {view.snapshots.map((snapshot) => {
              const status = STATUS[snapshot.status] ?? STATUS.incomplete;
              return (
                <tr key={snapshot.id} className="kg-snapshot-row border-t border-border" data-snapshot={snapshot.id}>
                  <td className="py-2" title={snapshot.id}>{snapshotDate(snapshot)}</td>
                  <td className="py-2">{snapshot.graph_count}</td>
                  <td className="py-2">{formatCount(snapshot.triple_count)}</td>
                  <td className="py-2">{formatBytes(snapshot.size_bytes)}</td>
                  <td className="py-2">
                    <Badge variant={status.variant} title={snapshot.error ?? undefined}>{status.label}</Badge>
                  </td>
                  <td className="py-2 text-right">
                    {snapshot.status === 'complete' ? (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={!canAct}
                        onClick={() => setStep({ kind: 'pick', snapshot })}
                        data-action="restore"
                      >
                        <RotateCcw size={14} aria-hidden="true" />
                        Restore…
                      </Button>
                    ) : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : null}
      {view && view.runs.length > 0 ? (
        <div className="kg-snapshot-runs text-sm">
          <h4 className="mb-1 font-medium">Latest runs</h4>
          <ul className="flex flex-col gap-1">
            {view.runs.slice(0, 5).map((run) => (
              <li key={run.run_id} className="flex items-center gap-2" data-run={run.run_id}>
                <span>{RUN_LABEL[run.job] ?? run.job}</span>
                {run.graph ? <span className="font-mono text-xs text-muted-foreground">{run.graph}</span> : null}
                <Badge variant={run.status === 'SUCCEEDED' ? 'success' : run.status === 'FAILED' || run.status === 'TIMED_OUT' ? 'destructive' : 'info'}>
                  {run.status.toLowerCase()}
                </Badge>
                {run.error ? <span className="text-destructive">{run.error}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {step?.kind === 'pick' ? (
        <RestorePicker
          snapshot={step.snapshot}
          onCancel={close}
          onGraph={(graph) => setStep({ kind: 'confirm-graph', snapshot: step.snapshot, graph })}
          onAll={() => setStep({ kind: 'warn-all', snapshot: step.snapshot })}
        />
      ) : null}
      {step?.kind === 'confirm-graph' ? (
        <ConfirmDialog
          open
          title="Restore this graph?"
          description={`${step.graph} is cleared, then reloaded from the snapshot of ${snapshotDate(step.snapshot)}. Changes made since are lost. Other graphs are not touched.`}
          confirmLabel="Restore graph"
          confirmText={step.snapshot.id}
          busy={busy}
          error={restoreError}
          onCancel={close}
          onConfirm={() => void restore(step.snapshot, { graph: step.graph })}
        />
      ) : null}
      {step?.kind === 'warn-all' ? (
        <ConfirmDialog
          open
          title="Restore the whole store?"
          description={`Every one of the ${step.snapshot.graph_count} graphs of this snapshot, system graphs included, is cleared and reloaded. Changes made to them since ${snapshotDate(step.snapshot)} are lost. Graphs created after the snapshot are kept.`}
          confirmLabel="Continue"
          onCancel={close}
          onConfirm={() => setStep({ kind: 'confirm-all', snapshot: step.snapshot })}
        />
      ) : null}
      {step?.kind === 'confirm-all' ? (
        <ConfirmDialog
          open
          title="Confirm: restore everything"
          description="This replaces every graph of the snapshot. It cannot be undone."
          confirmLabel="Restore everything"
          confirmText={step.snapshot.id}
          busy={busy}
          error={restoreError}
          onCancel={close}
          onConfirm={() => void restore(step.snapshot, { all: true })}
        />
      ) : null}
    </section>
  );
}
