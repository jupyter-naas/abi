'use client';

/**
 * What a session's agent works with, on one line: "Claude Code · Sonnet 5 · High". The one
 * component for it, wherever a session shows (its header, the session list, the runs of a
 * task, the coordinators, the Master).
 */
import { useTranslations } from 'next-intl';
import { settingsWords } from '@/lib/agent-sessions/settings';
import type { AgentSettings } from '@/lib/agent-sessions/types';
import { cn } from '@/lib/utils';
import './agent-session.css';

export function AgentSettingsLine({ settings, className }: { settings: AgentSettings | null; className?: string }) {
  const t = useTranslations('agentSessions.settings');
  const words = settingsWords(settings);
  return (
    <span
      className={cn('agent-session-settings', className)}
      title={t('title', { words })}
      data-testid="agent-settings-line"
    >
      {words}
    </span>
  );
}
