'use client';

/**
 * The Agent sessions panel: "New session", then the person's sessions in this workspace in
 * three groups (Waiting, Running, Recent). Each row shows the title (else the profile and the
 * start time), what its agent works with, a state mark and the last activity. More pages load on scroll.
 */
import { useEffect, useRef } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { AgentSettingsLine } from '@/components/agent-session/agent-settings-line';
import { useAgentSessionsList } from '@/components/agent-session/workspace-agent-sessions';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { groupSessions, lastActivity, sessionLabel, stateLabel } from '@/lib/agent-sessions/list-model';
import {
  agentSessionPath,
  newAgentSessionPath,
  parseAgentSessionsRoute,
} from '@/app/workspace/[workspaceId]/agent-sessions/lib/agent-sessions-route';
import '@/components/agent-session/agent-session.css';

export function AgentSessionsSection() {
  const t = useTranslations('shell.sidebar.agentSessions');
  const tCommon = useTranslations('common');
  const shared = useAgentSessionsList();
  const pathname = usePathname();
  const route = parseAgentSessionsRoute(pathname);
  const sentinel = useRef<HTMLDivElement>(null);
  const loadMore = shared?.loadMore;
  const hasMore = shared?.hasMore ?? false;
  const autoLoadKey = shared?.autoLoadKey ?? null;

  // One observer for each next page: it reads the page when "Show more" comes into view.
  // After a failed read there is none (no key) until the person clicks "Show more".
  useEffect(() => {
    const node = sentinel.current;
    if (!node || !autoLoadKey || !loadMore || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) loadMore();
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [autoLoadKey, loadMore]);

  if (!shared) return null;
  const { workspaceId, sessions, profiles, error } = shared;
  const groups = groupSessions(sessions ?? []);

  return (
    <div className="agent-session-list" data-agent-sessions-panel="">
      <Link
        href={newAgentSessionPath(workspaceId)}
        aria-current={route.isNew ? 'page' : undefined}
        className="shell-sidebar-home"
        data-testid="agent-sessions-new"
      >
        <Plus size={14} aria-hidden="true" />
        <span>{t('newSession')}</span>
      </Link>
      {error && (
        <Notice tone="error" className="agent-session-list-notice">
          {error}
        </Notice>
      )}
      {sessions === null && !error && (
        <div className="agent-session-list-loading" role="status" aria-busy="true">
          <Spinner size={14} />
          {t('loading')}
        </div>
      )}
      {sessions !== null && sessions.length === 0 && <p className="agent-session-list-empty">{t('empty')}</p>}
      {groups.map((group) => (
        <section key={group.key} className="agent-session-list-group" aria-label={group.label}>
          <p className="agent-session-list-label">{group.label}</p>
          {group.items.map((session) => {
            const active = route.sessionId === session.id;
            return (
              <Link
                key={session.id}
                href={agentSessionPath(workspaceId, session.id)}
                aria-current={active ? 'page' : undefined}
                className={`agent-session-list-row${active ? ' is-active' : ''}`}
                data-session-id={session.id}
              >
                <span
                  className={`agent-session-state-mark is-${session.state}`}
                  role="img"
                  aria-label={stateLabel(session.state)}
                  title={stateLabel(session.state)}
                />
                <span className="agent-session-list-row-text">
                  <span className="agent-session-list-row-head">
                    <span className="agent-session-list-row-title">{sessionLabel(session, profiles)}</span>
                    <span className="agent-session-list-row-time">{lastActivity(session)}</span>
                  </span>
                  <AgentSettingsLine settings={session.settings ?? null} />
                </span>
              </Link>
            );
          })}
        </section>
      ))}
      {hasMore && (
        <div ref={sentinel} className="agent-session-list-more">
          <Button variant="ghost" size="sm" onClick={loadMore} disabled={shared.loadingMore}>
            {shared.loadingMore && <Spinner size={12} />}
            {tCommon('showMore')}
          </Button>
        </div>
      )}
    </div>
  );
}
