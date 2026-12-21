'use client';

/**
 * Platform Settings › Knowledge graph › Read model: what the Knowledge graph and
 * Ontology pages read (lists, counts, search), derived from the triple store and kept in
 * Nexus's tables (#1737). Shows how many graphs and ontologies it holds, how many are
 * counted and indexed, the last rebuild, and "Rebuild" (a reconciliation; "Recount
 * everything" counts every graph again). Next to Snapshots: a restore is followed by a
 * rebuild.
 */
import { useCallback, useEffect, useState } from 'react';
import { DatabaseZap, RefreshCw } from 'lucide-react';
import { useFormatter } from 'next-intl';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { computedAgo } from '@/lib/computed-at';
import { formatCount } from '../data-model';
import { loadReadModel, rebuildReadModel, type ReadModelView } from './knowledge-graph-read-model-api';
import { headerWrap } from '@/components/ui/page-header';
import { cn } from '@/lib/utils';

/** "12 graphs · 12 counted · 11 indexed". */
export function readModelSummary(view: ReadModelView): string {
  const s = view.status;
  return [
    `${formatCount(s.graphs)} ${s.graphs === 1 ? 'graph' : 'graphs'}`,
    `${formatCount(s.graphs_counted)} counted`,
    `${formatCount(s.graphs_indexed)} indexed`,
    `${formatCount(s.ontologies)} ${s.ontologies === 1 ? 'ontology' : 'ontologies'}`,
  ].join(' · ');
}

export function KnowledgeGraphReadModel() {
  const format = useFormatter();
  const [view, setView] = useState<ReadModelView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [starting, setStarting] = useState<'rebuild' | 'full' | null>(null);

  const reload = useCallback(async () => {
    const answer = await loadReadModel();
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

  const rebuild = async (full: boolean) => {
    setStarting(full ? 'full' : 'rebuild');
    setMessage(null);
    const answer = await rebuildReadModel(full);
    setStarting(null);
    if (!answer.ok) {
      setError(answer.reason);
      return;
    }
    setError(null);
    setMessage(
      answer.data.inline
        ? 'Rebuild started in the API (no job host). The figures below update when it ends.'
        : `Rebuild started (run ${answer.data.run_id}).`,
    );
    void reload();
  };

  const last = view?.status.last_rebuild ?? null;
  const busy = starting !== null || view?.status.rebuilding === true;
  return (
    <section className="kg-read-model mt-8 flex flex-col gap-3" aria-labelledby="kg-read-model-title">
      <div className={cn(headerWrap.row, 'items-center gap-3')}>
        <div className={headerWrap.text}>
          <h3 id="kg-read-model-title" className="flex items-center gap-2 text-base font-semibold">
            <DatabaseZap size={16} aria-hidden="true" />
            Read model
          </h3>
          <p className="text-sm text-muted-foreground">
            What the Knowledge graph and Ontology pages list, count and search, derived from the triple store. A graph is
            counted again on every insert or delete through the triple store, or from its page&apos;s Recount.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => void rebuild(true)} disabled={busy} data-action="rebuild-full">
            Recount everything
          </Button>
          <Button size="sm" onClick={() => void rebuild(false)} disabled={busy} data-action="rebuild">
            {starting === 'rebuild' ? <Spinner size={14} /> : <RefreshCw size={14} aria-hidden="true" />}
            Rebuild
          </Button>
        </div>
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {view && !view.jobs_available ? (
        <Notice tone="warning">The job host is unavailable: Rebuild runs in the API.</Notice>
      ) : null}
      {message ? <Notice tone="success">{message}</Notice> : null}
      {view ? (
        <p className="text-sm" data-testid="read-model-summary">
          {readModelSummary(view)}
          {view.status.rebuilding ? (
            <Badge variant="info" className="ml-2">
              rebuilding
            </Badge>
          ) : null}
        </p>
      ) : null}
      {last ? (
        <p className="text-sm text-muted-foreground" data-testid="read-model-last" title={last.finished_at}>
          Last rebuilt here {computedAgo(format, last.finished_at) ?? last.finished_at}: {formatCount(last.counted)} counted,{' '}
          {formatCount(last.removed)} removed
          {last.failed.length ? `, ${last.failed.length} failed` : ''}.
        </p>
      ) : null}
      {view && view.runs.length > 0 ? (
        <div className="kg-read-model-runs text-sm">
          <h4 className="mb-1 font-medium">Latest runs</h4>
          <ul className="flex flex-col gap-1">
            {view.runs.slice(0, 5).map((run) => (
              <li key={run.run_id} className="flex items-center gap-2" data-run={run.run_id}>
                <span>{run.full ? 'Recount' : 'Rebuild'}</span>
                <Badge variant={run.status === 'SUCCEEDED' ? 'success' : run.status === 'FAILED' || run.status === 'TIMED_OUT' ? 'destructive' : 'info'}>
                  {run.status.toLowerCase()}
                </Badge>
                {run.error ? <span className="text-destructive">{run.error}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
