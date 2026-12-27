'use client';

import './system.css';
import '@/app/organizations/[orgId]/settings/users/users.css';

import { RefreshCw } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { OrgSettingsPageHeader } from '@/app/organizations/[orgId]/settings/components/org-settings-page-header';

/** A page's Refresh, the header's icon button: reloads what it shows, beyond its own polling. */
export function SystemRefresh({ onClick }: { onClick: () => void }) {
  const tc = useTranslations('common');
  return (
    <button
      type="button"
      className="org-settings-users-secondary-button"
      data-action="refresh"
      onClick={onClick}
      title={tc('refresh')}
      aria-label={tc('refresh')}
    >
      <RefreshCw size={16} />
    </button>
  );
}

/**
 * A page of the Platform Settings shell that fills its height: the title, its
 * actions, then a body that scrolls (or lays out its own panes when `flush`).
 * `bare`: the view draws its own title (it changes with what is open), no header here.
 */
export function SystemFrame({
  title,
  subtitle,
  badge,
  actions,
  flush = false,
  bare = false,
  children,
}: {
  title: string;
  subtitle: string;
  badge?: React.ReactNode;
  actions?: React.ReactNode;
  flush?: boolean;
  bare?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div className="system-page">
      {!bare && (
        <div className="system-page-header">
          <OrgSettingsPageHeader title={title} subtitle={subtitle} badge={badge} actions={actions} />
        </div>
      )}
      <div className={flush ? 'system-body system-body-flush' : 'system-body'}>{children}</div>
    </div>
  );
}
