'use client';

import { Blocks } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { EmptyState } from '@/components/ui/empty-state';

/**
 * A settings page of something the caller may not use in the workspace (a feature they do not
 * hold, or no agent, app, workflow or pipeline of that kind they may use): nothing to manage.
 */
export function NotInWorkspace({ label }: { label: string }) {
  const t = useTranslations('settings.workspace.notInWorkspace');
  return (
    <EmptyState framed
      icon={<Blocks size={40} className="opacity-40" />}
      title={t('title', { label })}
      description={t('description')}
    />
  );
}
