'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useParams } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import {
  CheckCircle2,
  Clock,
  CircleSlash,
  ExternalLink,
  Loader2,
  Play,
  RefreshCw,
  XCircle,
} from 'lucide-react';
import { authFetch } from '@/stores/auth';
import { cn } from '@/lib/utils';
import { useText, type Text } from '@/i18n/message';
import { duration as formatDuration, type Formatter } from '@/i18n/format';
import { BranchChip, btnOutline, failureText, readJson, useTimeAgo } from '../pulls/_components/prkit';

interface WorkflowRun {
  id: number;
  name: string;
  workflow_id: string;
  display_title: string;
  run_number: number;
  event: string;
  status: string;
  head_branch: string;
  head_sha: string;
  url: string;
  created_at: string | null;
  run_started_at: string | null;
  updated_at: string | null;
}

const RUNNING = new Set(['running', 'in_progress', 'waiting', 'queued', 'blocked']);

function statusUI(status: string): { Icon: typeof CheckCircle2; cls: string; spin?: boolean } {
  switch (status) {
    case 'success':
      return { Icon: CheckCircle2, cls: 'text-emerald-600' };
    case 'failure':
    case 'error':
      return { Icon: XCircle, cls: 'text-red-600' };
    case 'cancelled':
    case 'skipped':
      return { Icon: CircleSlash, cls: 'text-muted-foreground' };
    case 'running':
    case 'in_progress':
      return { Icon: Loader2, cls: 'text-amber-500', spin: true };
    default:
      return { Icon: Clock, cls: 'text-amber-500' }; // waiting / queued / unknown
  }
}

/** "42 s", "3 min 05 s": how long a run took (or has taken), in the page's language. */
function duration(format: Formatter, start: string | null, end: string | null, live: boolean): string {
  if (!start) return '';
  const s = new Date(start).getTime();
  const e = live || !end ? Date.now() : new Date(end).getTime();
  if (Number.isNaN(s) || Number.isNaN(e) || e < s) return '';
  const sec = Math.round((e - s) / 1000);
  if (sec < 60) return formatDuration(format, sec * 1000);
  const unit = (value: number, name: 'minute' | 'second') =>
    format.number(value, { style: 'unit', unit: name, unitDisplay: 'narrow' });
  return `${unit(Math.floor(sec / 60), 'minute')} ${unit(sec % 60, 'second')}`;
}

export default function RepoActionsPage() {
  const t = useTranslations('code.actions');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const timeAgo = useTimeAgo();
  const params = useParams();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const owner = typeof params?.owner === 'string' ? params.owner : '';
  const repo = typeof params?.repo === 'string' ? params.repo : '';
  const repoId = `${owner}/${repo}`;
  const q = `workspace_id=${encodeURIComponent(workspaceId)}&repo_id=${encodeURIComponent(repoId)}`;

  const [runs, setRuns] = useState<WorkflowRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<Text | null>(null);
  const pollRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const refresh = useCallback(async () => {
    if (!workspaceId || !repoId) return;
    try {
      const data = await readJson<WorkflowRun[]>(
        await authFetch(`/api/code-review/actions/runs?${q}`),
      );
      setRuns(data);
      setError(null);
    } catch (e) {
      setError(failureText(e));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Auto-refresh while any run is in flight.
  useEffect(() => {
    if (!runs.some((r) => RUNNING.has(r.status))) return;
    pollRef.current = setTimeout(() => void refresh(), 5000);
    return () => {
      if (pollRef.current) clearTimeout(pollRef.current);
    };
  }, [runs, refresh]);

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-shrink-0 items-center gap-2 border-b border-border/50 px-4 py-2">
        <span className="text-sm font-medium">{t('title')}</span>
        <span className="text-xs text-muted-foreground">{format.number(runs.length)}</span>
        <button
          onClick={() => void refresh()}
          className={cn(btnOutline, 'ms-auto px-2.5 py-1 text-xs')}
        >
          <RefreshCw size={14} />
          {tc('refresh')}
        </button>
      </div>

      {error && (
        <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600">
          {text(error)}
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto">
        {loading ? (
          <div className="flex items-center justify-center gap-2 p-8 text-sm text-muted-foreground">
            <Loader2 size={16} className="animate-spin" /> {tc('loading')}
          </div>
        ) : runs.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2 p-12 text-center text-sm text-muted-foreground">
            <Play size={26} className="opacity-40" />
            <p>{t('empty')}</p>
            <p className="text-xs">
              {t.rich('emptyHint', {
                path: (chunks) => <code dir="ltr" className="font-mono">{chunks}</code>,
              })}
            </p>
          </div>
        ) : (
          <ul className="divide-y divide-border/40">
            {runs.map((r) => {
              const { Icon, cls, spin } = statusUI(r.status);
              const live = RUNNING.has(r.status);
              const dur = duration(format, r.run_started_at, r.updated_at, live);
              return (
                <li key={r.id} className="hover:bg-workspace-accent-5">
                  <a
                    href={r.url}
                    target="_blank"
                    rel="noreferrer"
                    className="flex items-start gap-3 px-4 py-3"
                    title={t('openLogs')}
                  >
                    <Icon size={16} className={cn('mt-0.5 flex-shrink-0', cls, spin && 'animate-spin')} />
                    <div className="min-w-0 flex-1">
                      <p dir="auto" className="truncate text-sm font-semibold [text-align:match-parent] [text-align:-webkit-match-parent]">
                        {r.display_title || r.name}
                      </p>
                      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
                        <span className="font-medium text-foreground/80">{r.name}</span>
                        <span>#{r.run_number}</span>
                        <span>{r.event}</span>
                        <BranchChip name={r.head_branch} />
                        {r.head_sha && (
                          <code dir="ltr" className="rounded bg-muted px-1 py-0.5 font-mono text-[10px]">
                            {r.head_sha.slice(0, 7)}
                          </code>
                        )}
                        <span>{timeAgo(r.run_started_at || r.created_at)}</span>
                      </div>
                    </div>
                    <div className="flex flex-shrink-0 items-center gap-2 text-xs text-muted-foreground">
                      {dur && <span className="tabular-nums">{dur}</span>}
                      <ExternalLink size={13} className="opacity-60" />
                    </div>
                  </a>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </div>
  );
}
