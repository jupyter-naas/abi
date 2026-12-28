'use client';

import { useTranslations } from 'next-intl';
import { Lock } from 'lucide-react';
import { EmptyState } from '@/components/ui/empty-state';

/**
 * Settings of a workspace or an organization IAM gives the caller no section of, opened by
 * URL: nothing of them is shown. The menus and the dock offer no link here on the same rule.
 */
export function SettingsNoAccess({ of }: { of: 'workspace' | 'organization' }) {
  const t = useTranslations('settings.workspace.shared.noAccess');
  return (
    <EmptyState framed
      icon={<Lock size={40} className="opacity-40" />}
      title={t('title')}
      description={t('description', { of })}
    />
  );
}
