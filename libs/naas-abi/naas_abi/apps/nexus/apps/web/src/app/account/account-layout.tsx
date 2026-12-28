'use client';

import { getWorkspaceHomePath } from '@/lib/feature-access';
import { useEffect, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useWorkspaceStore } from '@/stores/workspace';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useRememberSettingsPath } from '@/hooks/use-remember-settings-scope';
import { useSettingsTabs } from '@/hooks/use-settings-levels';
import { loadOrgBranding, resolveWorkspaceOrgId } from '@/lib/org-branding';
import { SettingsLevelsNav } from '@/components/settings/settings-levels-nav';
import { SettingsLayoutRoot, useWorkspaceReturnPath } from '@/components/settings/settings-shell';
import { SettingsShellHeader } from '@/components/settings/settings-shell-header';
import { parseAccountRoute } from './lib/account-route';
import '@/app/organizations/[orgId]/settings/org-settings-layout.css';

/** The account's settings shell (the server `layout.tsx` gives it the `account` namespace). */
export function AccountLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const isMobile = useIsMobile();
  const t = useTranslations('shell.accountNav');
  const tc = useTranslations('common');
  const { isDetail, sectionId } = parseAccountRoute(pathname);
  const sectionLabel = sectionId ? t(sectionId) : null;
  const showMobileList = isMobile && !isDetail;
  const showMobileDetail = isMobile && isDetail;
  const currentWorkspaceId = useWorkspaceStore((state) => state.currentWorkspaceId);
  const workspaceOrgId = useWorkspaceStore(
    (state) => state.workspaces.find((w) => w.id === state.currentWorkspaceId)?.organizationId,
  );
  const [borderRadius, setBorderRadius] = useState('0');
  const { tabs, level, pagesReady } = useSettingsTabs();

  // Every account page opens; the index is the phone's list, never reopened.
  useRememberSettingsPath(sectionLabel ? pathname : null);

  useEffect(() => {
    let cancelled = false;
    const fetchOrgBranding = async () => {
      if (!currentWorkspaceId) {
        setBorderRadius('0');
        return;
      }
      const orgId = await resolveWorkspaceOrgId(currentWorkspaceId, workspaceOrgId);
      const branding = orgId ? await loadOrgBranding(orgId) : null;
      if (!cancelled) setBorderRadius(branding?.borderRadius ?? '0');
    };

    fetchOrgBranding();

    const handleBrandingUpdate = () => {
      fetchOrgBranding();
    };

    window.addEventListener('org-branding-updated', handleBrandingUpdate);
    return () => {
      cancelled = true;
      window.removeEventListener('org-branding-updated', handleBrandingUpdate);
    };
  }, [currentWorkspaceId, workspaceOrgId]);

  const workspaceHref = useWorkspaceReturnPath(
    currentWorkspaceId ? getWorkspaceHomePath(currentWorkspaceId) : '/',
    currentWorkspaceId
  );

  const handleBack = () => {
    if (showMobileDetail) {
      router.push('/account');
      return;
    }
    router.push(workspaceHref);
  };

  const showNav = !showMobileDetail;
  const showMain = !showMobileList;

  return (
    <SettingsLayoutRoot borderRadius={borderRadius}>
      <div className="org-settings-layout-left">
        <SettingsShellHeader
          detailTitle={showMobileDetail ? sectionLabel : null}
          // A phone opens Account alone (D3 of #2094, #2100): no level tabs.
          tabs={isMobile ? undefined : tabs}
          tabsPending={!isMobile && !pagesReady}
          onBack={handleBack}
          backAriaLabel={showMobileDetail ? t('backToSettings') : tc('backToWorkspace')}
        />

        <div
          data-org-settings-body=""
          className={
            showMobileList
              ? 'org-settings-layout-body org-settings-layout-body-mobile-list'
              : showMobileDetail
                ? 'org-settings-layout-body org-settings-layout-body-mobile-detail'
                : 'org-settings-layout-body'
          }
        >
          {showNav && <SettingsLevelsNav level={level} mobileList={showMobileList} />}

          {showMain && (
            <div className="org-settings-layout-main">
              <div className="org-settings-layout-content">{children}</div>
            </div>
          )}
        </div>
      </div>
    </SettingsLayoutRoot>
  );
}
