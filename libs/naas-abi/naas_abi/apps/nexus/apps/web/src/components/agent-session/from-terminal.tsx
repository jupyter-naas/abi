'use client';

import { SquareTerminal } from 'lucide-react';
import { useTranslations } from 'next-intl';

/** The mark of what the owner did in the agent's own terminal (`source: "terminal"`). */
export function FromTerminal() {
  const t = useTranslations('agentSessions.timeline');
  return (
    <span className="agent-session-from-terminal" data-testid="agent-session-from-terminal">
      <SquareTerminal size={12} aria-hidden="true" />
      {t('fromTerminal')}
    </span>
  );
}
