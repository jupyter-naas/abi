'use client';

import type { ReactNode } from 'react';
import { Bot } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { EmptyState } from '@/components/ui/empty-state';

/** What a session is, for a person who has none, and the button that starts the first one. */
export function NoSessionYet({ action }: { action: ReactNode }) {
  const t = useTranslations('agentSessions.pages');
  return <EmptyState icon={<Bot size={28} strokeWidth={1.5} aria-hidden="true" />} title={t('none')} description={t('noneDetail')} action={action} />;
}
