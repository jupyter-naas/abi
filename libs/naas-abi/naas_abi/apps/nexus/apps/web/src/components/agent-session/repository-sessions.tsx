'use client';

/**
 * The person's agent sessions on one repository, newest first: state, title, branch, person and
 * the last activity. `branch` keeps those of one branch. Read again every 20 seconds while the
 * page is visible, so a session that waits for an answer shows.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { Bot, GitBranch } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { usePoll } from '@/app/settings/system/use-poll';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Ltr } from '@/components/ui/ltr';
import { LoadError } from '@/components/ui/notice';
import { Loading, Spinner } from '@/components/ui/spinner';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import { appendPage, lastActivity, mergeFirstPage, sessionLabel, stateLabel, stateTone } from '@/lib/agent-sessions/list-model';
import type { AgentProfile, AgentSession } from '@/lib/agent-sessions/types';
import { AgentSettingsLine } from './agent-settings-line';
import './agent-session.css';

const POLL_MS = 20_000;
const PAGE_SIZE = 50;

export function RepositorySessions({
  workspaceId,
  repoId,
  branch,
  api,
  profiles,
  person,
  sessionHref,
  start,
}: {
  workspaceId: string;
  repoId: string;
  /** Only the sessions on this branch ('' or none: every branch). */
  branch?: string;
  api: AgentSessionsApi;
  profiles?: Readonly<Record<string, AgentProfile>>;
  /** The name of the person: the list holds their own sessions only. */
  person: string;
  sessionHref: (sessionId: string) => string;
  /** The button of an empty list. */
  start?: React.ReactNode;
}) {
  const t = useTranslations('agentSessions.repository');
  const tc = useTranslations('common');
  const [sessions, setSessions] = useState<AgentSession[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [reloads, setReloads] = useState(0);
  const more = useRef<AbortController | null>(null);

  // Another repository, or another branch: nothing of the last list stays.
  useEffect(() => {
    setSessions(null);
    setCursor(null);
    setFailed(false);
    setLoadingMore(false);
    return () => more.current?.abort();
  }, [api, workspaceId, repoId, branch]);

  const read = useCallback(
    (signal: AbortSignal, from?: string) =>
      api.list({ workspaceId, repository: repoId, branch: branch || undefined, cursor: from, limit: PAGE_SIZE, signal }),
    [api, workspaceId, repoId, branch],
  );

  usePoll(
    (signal) =>
      read(signal).then(
        (page) => {
          if (signal.aborted) return;
          setFailed(false);
          setSessions((current) => {
            // Later pages already read stay; the cursor stays theirs.
            if (current === null || current.length <= page.items.length) setCursor(page.cursor);
            return current === null ? page.items : mergeFirstPage(current, page.items);
          });
        },
        () => {
          if (!signal.aborted) setFailed(true);
        },
      ),
    POLL_MS,
    Boolean(workspaceId && repoId),
    [read, reloads],
  );

  const loadMore = () => {
    if (!cursor || loadingMore) return;
    const controller = new AbortController();
    more.current = controller;
    setLoadingMore(true);
    read(controller.signal, cursor).then(
      (page) => {
        if (controller.signal.aborted) return;
        setSessions((current) => appendPage(current ?? [], page.items));
        setCursor(page.cursor);
        setLoadingMore(false);
      },
      () => {
        if (controller.signal.aborted) return;
        setFailed(true);
        setLoadingMore(false);
      },
    );
  };

  const error = failed && <LoadError onRetry={() => setReloads((n) => n + 1)}>{t('listFailed')}</LoadError>;
  if (sessions === null) return error || <Loading label={tc('loading')} />;
  if (sessions.length === 0) {
    return (
      error || (
        <EmptyState
          icon={<Bot size={28} strokeWidth={1.5} aria-hidden="true" />}
          title={branch ? t('emptyBranch') : t('empty')}
          description={t('emptyHint')}
          action={start}
        />
      )
    );
  }
  return (
    <div className="repository-sessions">
      {error}
      <ul className="repository-sessions-list" aria-label={t('label')}>
        {sessions.map((session) => (
          <li key={session.id}>
            <Link href={sessionHref(session.id)} className="repository-sessions-row" data-session-id={session.id} data-state={session.state}>
              <Badge variant={stateTone(session.state)} className="repository-sessions-state">
                {stateLabel(session.state)}
              </Badge>
              <span className="repository-sessions-text">
                <span className="repository-sessions-title" dir="auto">
                  {sessionLabel(session, profiles)}
                </span>
                <span className="repository-sessions-line">
                  {session.branch && (
                    <span className="repository-sessions-branch">
                      <GitBranch size={12} aria-hidden="true" />
                      <Ltr>{session.branch}</Ltr>
                    </span>
                  )}
                  <span dir="auto">{person}</span>
                  <AgentSettingsLine settings={session.settings ?? null} />
                </span>
              </span>
              <span className="repository-sessions-time">{lastActivity(session)}</span>
            </Link>
          </li>
        ))}
      </ul>
      {cursor && (
        <Button variant="secondary" size="sm" onClick={loadMore} disabled={loadingMore}>
          {loadingMore && <Spinner size={12} />}
          {tc('loadMore')}
        </Button>
      )}
    </div>
  );
}
