'use client';

import { getWorkspaceHomePath } from '@/lib/feature-access';
import { useMemo } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { RefreshCw, ShieldCheck } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useRememberSettingsPath } from '@/hooks/use-remember-settings-scope';
import { usePlatformSettingsAccess } from '@/hooks/use-platform-settings-access';
import { useSettingsTabs } from '@/hooks/use-settings-levels';
import { useWorkspaceStore } from '@/stores/workspace';
import { useTenant, useTenantStatus } from '@/contexts/tenant-context';
import { platformBrand } from '@/lib/platform-colors';
import { SettingsLevelsNav } from '@/components/settings/settings-levels-nav';
import { SettingsLayoutRoot, useWorkspaceReturnPath, type SettingsBrand } from '@/components/settings/settings-shell';
import { SettingsDesktopOnly, SettingsShellHeader } from '@/components/settings/settings-shell-header';
import {
  holds,
  laysOutOwnPanes,
  parsePlatformSettingsRoute,
  PLATFORM_SETTINGS_INDEX,
  READ_SYSTEM,
  visiblePlatformSettingsGroups,
} from './lib/nav';
import { usePlatformSettingsNavText } from './lib/nav-text';
import { JobFailuresContext, useJobFailures } from './system/orchestrations/failures';
import { createJobsApi } from './system/orchestrations/jobs-api';
import { systemViewPath } from './system/system-tabs';
import { platformAccessPath } from '@/components/access/access-paths';
import {
  PendingApprovalsContext,
  pendingApprovalsBadge,
  usePendingApprovals,
} from '@/components/access/approvals/pending-approvals';
import { createIamAdminApi } from '@/lib/iam-admin/api';
// Same shell as Organization Settings, so both settings areas look alike.
import '@/app/organizations/[orgId]/settings/org-settings-layout.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/organizations/[orgId]/settings/users/users.css';
import './platform-settings.css';

/** No item for this caller, or not this one: the 403 of Platform Settings. */
function PlatformSettingsForbidden({ onRetry }: { onRetry?: () => void }) {
  const t = useTranslations('settings.platform.forbidden');
  const tc = useTranslations('common');
  const error = !!onRetry;
  return (
    <div className="org-settings-empty">
      <div className="org-settings-empty-icon">
        <ShieldCheck size={24} />
      </div>
      <p className="org-settings-empty-title">
        {error ? t('checkFailedTitle') : t('noAccessTitle')}
      </p>
      <p className="org-settings-empty-body">
        {error ? t('checkFailedBody') : t('noAccessBody')}
      </p>
      {error && (
        <button
          type="button"
          className="org-settings-users-secondary-button platform-settings-retry"
          onClick={onRetry}
        >
          <RefreshCw size={16} />
          {tc('tryAgain')}
        </button>
      )}
    </div>
  );
}

export function PlatformSettingsLayout({ children }: { children: React.ReactNode }) {
  // The platform's own colors (Platform Settings › General), not the last workspace's.
  const tenant = useTenant();
  const { loaded: tenantLoaded } = useTenantStatus();
  const brand = platformBrand(tenant, tenantLoaded);
  const t = useTranslations('settings.platform');
  // A phone opens Account alone (#2100, D3): none of the settings' reads start.
  const isMobile = useIsMobile();
  if (isMobile) return <SettingsDesktopOnly label={t('title')} brand={brand} />;
  return <PlatformSettingsShell brand={brand}>{children}</PlatformSettingsShell>;
}

function PlatformSettingsShell({ brand, children }: { brand: SettingsBrand | null; children: React.ReactNode }) {
  const pathname = usePathname() ?? PLATFORM_SETTINGS_INDEX;
  const router = useRouter();
  const t = useTranslations('settings.platform');
  const tAccount = useTranslations('shell.accountNav');
  const tCommon = useTranslations('common');
  const navText = usePlatformSettingsNavText();
  const { status, actions, retry } = usePlatformSettingsAccess({ fresh: true });
  const currentWorkspaceId = useWorkspaceStore((state) => state.currentWorkspaceId);
  const groups = useMemo(() => visiblePlatformSettingsGroups(actions, navText), [actions, navText]);
  const { tabs, level, pagesReady } = useSettingsTabs();

  // Runs that failed since the admin last looked: the Jobs item's badge, and the Jobs page.
  const jobsApi = useMemo(() => createJobsApi(), []);
  const jobFailures = useJobFailures(jobsApi, pagesReady && holds(READ_SYSTEM, actions));
  const failures = jobFailures.failures;
  const jobsBadge =
    failures && failures.count > 0 ? (failures.more ? `${failures.count}+` : String(failures.count)) : null;
  const badgeTitle =
    failures && failures.count > 0
      ? t('jobsBadgeTitle', { count: failures.count, more: failures.more ? 'true' : 'false' })
      : null;
  // Modules waiting for a decision: the Module approvals item's badge, reloaded by the page.
  const iamApi = useMemo(() => createIamAdminApi(), []);
  const pendingApprovals = usePendingApprovals(iamApi, pagesReady && holds({ action: 'iam:ListManifests' }, actions));
  const approvalsBadge = useMemo(
    () => pendingApprovalsBadge(pendingApprovals.count, (count) => t('approvalsBadgeTitle', { count })),
    [pendingApprovals.count, t]
  );
  const badges = useMemo(() => {
    const shown = {
      ...(jobsBadge && { [systemViewPath('orchestrations')]: { text: jobsBadge, title: badgeTitle ?? '' } }),
      ...(approvalsBadge && { [platformAccessPath('approvals')]: approvalsBadge }),
    };
    return Object.keys(shown).length > 0 ? shown : undefined;
  }, [jobsBadge, badgeTitle, approvalsBadge]);

  const { item, table, rowId } = parsePlatformSettingsRoute(pathname);
  const isTables = item?.id === 'tables';
  // System, Observability, Resources and Data lay out their own panes, edge to edge; the
  // Administration pages keep the organization pages' margins.
  const isFramed = !!item && laysOutOwnPanes(item);
  // A table page fills the height: the table scrolls, not the page (headers stay visible).
  const fillsHeight = isTables && !!table && !rowId;

  const workspaceHref = useWorkspaceReturnPath(
    currentWorkspaceId ? getWorkspaceHomePath(currentWorkspaceId) : '/',
    currentWorkspaceId
  );

  const handleBack = () => router.push(workspaceHref);

  const ready = status === 'ready';
  const allowed = ready && (item ? holds(item.needs, actions) : groups.length > 0);
  // Reopened only once the page opens: not while the access is read, refused, or the index.
  useRememberSettingsPath(item && allowed ? pathname : null);

  let content: React.ReactNode;
  // The page starts with the platform's access read. A refusal replaces it once that read answers.
  // The organization list is only for the other tabs.
  if (status === 'error') content = <PlatformSettingsForbidden onRetry={retry} />;
  else if (status !== 'checking' && !allowed) content = <PlatformSettingsForbidden />;
  else content = children;

  return (
    <JobFailuresContext.Provider value={jobFailures}>
    <PendingApprovalsContext.Provider value={pendingApprovals}>
      <SettingsLayoutRoot brand={brand} className="platform-settings-root">
        <div className="org-settings-layout-left">
          <SettingsShellHeader
            tabs={tabs}
            tabsPending={!pagesReady}
            onBack={handleBack}
            backAriaLabel={tCommon('backToWorkspace')}
          />

          <div data-org-settings-body="" className="org-settings-layout-body">
            <SettingsLevelsNav level={level} badges={badges} />

            <div
              className={[
                'org-settings-layout-main',
                fillsHeight && 'platform-settings-main-fill',
                isFramed && allowed && 'platform-settings-main-framed',
              ]
                .filter(Boolean)
                .join(' ')}
            >
              <div
                className={[
                  'org-settings-layout-content',
                  isTables && !!table && 'platform-settings-content-wide',
                  fillsHeight && 'platform-settings-content-fill',
                  isFramed && allowed && 'platform-settings-content-framed',
                ]
                  .filter(Boolean)
                  .join(' ')}
              >
                {content}
              </div>
            </div>
          </div>
        </div>
      </SettingsLayoutRoot>
    </PendingApprovalsContext.Provider>
    </JobFailuresContext.Provider>
  );
}
