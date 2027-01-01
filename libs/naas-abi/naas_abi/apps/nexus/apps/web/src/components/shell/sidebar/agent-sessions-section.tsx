'use client';

/**
 * The Agent sessions panel: "New session", then the person's sessions in this workspace in
 * three groups (Needs you, At work, Earlier), a `SessionRow` each. More pages load on scroll. On a phone
 * this is the whole page, so it also says what a session is when there is none.
 */
import { useEffect, useRef } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { NoSessionYet } from '@/components/agent-session/no-session-yet';
import { SessionGroups } from '@/components/agent-session/session-groups';
import { useAgentSessionsList } from '@/components/agent-session/workspace-agent-sessions';
import { Button, buttonVariants } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { Spinner } from '@/components/ui/spinner';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { groupSessions } from '@/lib/agent-sessions/list-model';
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
  const phone = useIsMobile();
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
        className="shell-sidebar-home touch-target"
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
        <SkeletonGroup label={t('loading')} className="agent-session-list-loading">
          {[0, 1, 2, 3].map((row) => (
            <div key={row}>
              <Skeleton className="w-5/6" />
              <Skeleton className="h-2.5 w-1/2" />
            </div>
          ))}
        </SkeletonGroup>
      )}
      {sessions !== null && sessions.length === 0 && phone && (
        <NoSessionYet
          action={
            <Link href={newAgentSessionPath(workspaceId)} className={buttonVariants()}>
              {t('newSession')}
            </Link>
          }
        />
      )}
      <SessionGroups groups={groups} hrefOf={(session) => agentSessionPath(workspaceId, session.id)} openId={route.sessionId} profiles={profiles} />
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
