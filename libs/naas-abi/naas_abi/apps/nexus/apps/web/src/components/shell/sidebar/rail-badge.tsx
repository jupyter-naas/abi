'use client';

/**
 * A badge on an item of the first sidebar (the rail): something there needs looking at.
 * Each section that has one says so here (`useRailBadges`); the rail draws it on the icon,
 * or at the end of the row when the rail shows labels, and says it to screen readers.
 */
import { useTranslations } from 'next-intl';
import { msg, useText, type Message } from '@/i18n/message';
import { cn } from '@/lib/utils';
import type { SidebarSection } from '@/stores/workspace';
import { failuresBadge, useWorkspaceOrchestrations } from '@/components/orchestrations/workspace-orchestrations';
import { useWorkspaceAgentSessions } from '@/components/agent-session/workspace-agent-sessions';

export type RailBadge = {
  /** What it shows: a count ("3", "50+"). */
  text: string;
  /** What it means, for the tip and screen readers. */
  title: Message;
};

export type RailBadges = Partial<Record<SidebarSection, RailBadge>>;

/** The orchestrations' failed runs not seen yet, as a badge. */
export function orchestrationsBadge(text: string | null): RailBadge | null {
  if (!text) return null;
  const count = Number.parseInt(text, 10) || 0;
  return {
    text,
    title: text.endsWith('+')
      ? msg('shell.sidebar.rail.failedRunsAtLeast', { count })
      : msg('shell.sidebar.rail.failedRuns', { count }),
  };
}

/** The person's agent sessions that wait for them (a permission, a question), as a badge. */
export function agentSessionsBadge(text: string | null): RailBadge | null {
  if (!text) return null;
  const count = Number.parseInt(text, 10) || 0;
  return {
    text,
    title: text.endsWith('+')
      ? msg('shell.sidebar.rail.sessionsWaitAtLeast', { count })
      : msg('shell.sidebar.rail.sessionsWait', { count }),
  };
}

/** Every section's badge in the current workspace. */
export function useRailBadges(): RailBadges {
  const orchestrations = useWorkspaceOrchestrations();
  const agentSessions = useWorkspaceAgentSessions();
  const badges: RailBadges = {};
  const failed = orchestrationsBadge(failuresBadge(orchestrations?.failures ?? null));
  if (failed) badges.orchestrations = failed;
  const waiting = agentSessionsBadge(agentSessions?.waiting ?? null);
  if (waiting) badges['agent-sessions'] = waiting;
  return badges;
}

/** The item's accessible name, its badge said after it: "Orchestrations, 3 failed runs…". */
export function useRailLabel(): (label: string, badge: RailBadge | null | undefined) => string {
  const t = useTranslations('shell.sidebar.rail');
  const text = useText();
  return (label, badge) => (badge ? t('badgedLabel', { label, badge: text(badge.title) }) : label);
}

export function RailBadgeMark({ badge, labeled }: { badge: RailBadge | null | undefined; labeled: boolean }) {
  const text = useText();
  if (!badge) return null;
  return (
    <span
      aria-hidden="true"
      data-rail-badge=""
      title={text(badge.title)}
      className={cn(
        'pointer-events-none flex h-4 min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-micro font-semibold leading-none text-destructive-foreground',
        labeled ? 'ms-auto' : 'absolute -end-1 -top-1 ring-2 ring-background',
      )}
    >
      {badge.text}
    </span>
  );
}
