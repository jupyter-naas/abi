'use client';

import { getWorkspaceHomePath } from '@/lib/feature-access';
import { useCallback, useEffect } from 'react';
import { useTranslations } from 'next-intl';
import { useParams, usePathname, useRouter } from 'next/navigation';
import { useWorkspaceStore } from '@/stores/workspace';
import {
  settingsItemFor,
  settingsItemShown,
  settingsLandingPath,
  settingsPageOpens,
  useWorkspaceSettingsText,
} from '@/components/shell/settings-nav';
import { SettingsNoAccess } from '@/components/settings/settings-no-access';
import { SettingsLevelsNav } from '@/components/settings/settings-levels-nav';
import { SettingsLayoutRoot, useWorkspaceReturnPath, type SettingsBrand } from '@/components/settings/settings-shell';
import { SettingsDesktopOnly, SettingsShellHeader } from '@/components/settings/settings-shell-header';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useRememberSettingsPath } from '@/hooks/use-remember-settings-scope';
import { useSettingsTabs } from '@/hooks/use-settings-levels';
import { useWorkspaceSettingsAccessView } from '@/hooks/use-workspace-settings-access';
import { reloadWorkspaceResources, useWorkspaceResources } from '@/hooks/use-workspace-resources';
import { SettingsReloadProvider } from '@/components/settings/settings-reload';
import { NotInWorkspace } from './not-in-workspace';
import '@/app/organizations/[orgId]/settings/org-settings-layout.css';

// Service embeds use the whole content area instead of the centered column every
// other settings page uses.
const SERVICE_PAGE_PATTERN = /\/settings\/services\/[^/]+$/;

const INDEX_PATTERN = /^\/workspace\/[^/]+\/settings\/?$/;

export function WorkspaceSettingsLayoutRoot({ children }: { children: React.ReactNode }) {
  const workspaceId = useParams()?.workspaceId as string | undefined;
  const theme = useWorkspaceStore((state) => state.workspaces.find((w) => w.id === workspaceId)?.theme);
  const brand = { primary: theme?.primaryColor ?? null, accent: theme?.accentColor ?? null };
  // A phone opens Account alone (#2100, D3): none of the settings' reads start.
  const isMobile = useIsMobile();
  const t = useTranslations('settings.workspace.layout');
  if (isMobile) return <SettingsDesktopOnly label={t('desktopOnly')} brand={brand} />;
  return (
    <WorkspaceSettingsLayout workspaceId={workspaceId} brand={brand}>
      {children}
    </WorkspaceSettingsLayout>
  );
}

function WorkspaceSettingsLayout({
  workspaceId,
  brand,
  children,
}: {
  workspaceId: string | undefined;
  brand: SettingsBrand;
  children: React.ReactNode;
}) {
  const settingsText = useWorkspaceSettingsText();
  const tc = useTranslations('common');
  const pathname = usePathname() ?? '';
  const router = useRouter();
  const fetchWorkspaces = useWorkspaceStore((state) => state.fetchWorkspaces);
  const isFullPage = SERVICE_PAGE_PATTERN.test(pathname);
  const isIndex = INDEX_PATTERN.test(pathname);
  const { tabs, level, pagesReady } = useSettingsTabs();
  const item = settingsItemFor(pathname);
  // General carries the workspace's features. Analytics and Access do not wait for it,
  // and they do not start that read.
  const holdsForTabs = (!item || item.href === '/settings/general') && !pagesReady;
  const wantsResources = !!item && (!!item.feature || !!item.kinds || (pagesReady && item.href === '/settings/general'));

  // Reload: the workspaces and what this one has.
  const reload = useCallback(
    () => Promise.all([fetchWorkspaces(), reloadWorkspaceResources(workspaceId)]),
    [fetchWorkspaces, workspaceId]
  );
  // A page of something the caller may not use here has nothing to manage.
  // Read again when a page that lists them opens: a module or a policy changed since shows.
  const { status: resourcesStatus, resources } = useWorkspaceResources(wantsResources ? workspaceId : undefined, {
    refresh: wantsResources,
  });
  const outsideSet = Boolean(item && resources && !settingsItemShown(item, resources));
  // Who may open these pages at all: the dock's rule (useWorkspaceSettingsAccess). Someone
  // who holds only `iam:` rights here goes to the first page of Access they hold; anyone else
  // is told no.
  const { access, iam } = useWorkspaceSettingsAccessView();
  const opens = isIndex ? true : settingsPageOpens(access, pathname, undefined, iam);
  useEffect(() => {
    if (access === 'iam' && opens === false && workspaceId) {
      router.replace(`/workspace/${workspaceId}${settingsLandingPath(access, iam)}`);
    }
  }, [access, iam, opens, workspaceId, router]);
  // Only a page of the column that opens is reopened: not the index, a former URL that
  // redirects, nor a page refused, outside the set, or not decided yet.
  const resourcesDecide = !!item && (!!item.feature || !!item.kinds);
  useRememberSettingsPath(
    item && opens === true && !outsideSet && (!resourcesDecide || resourcesStatus === 'ready') ? pathname : null
  );
  const page =
    holdsForTabs || opens === null || (access === 'iam' && opens === false) ? null : opens === false ? (
      <SettingsNoAccess of="workspace" />
    ) : outsideSet && item && resources ? (
      <NotInWorkspace label={settingsText.item(item.id)} />
    ) : (
      children
    );

  const workspaceHref = useWorkspaceReturnPath(
    workspaceId ? getWorkspaceHomePath(workspaceId) : '/',
    workspaceId
  );
  const handleBack = () => router.push(workspaceHref);

  return (
    <SettingsLayoutRoot brand={brand}>
      <div className="org-settings-layout-left">
        <SettingsShellHeader
          tabs={tabs}
          tabsPending={!pagesReady}
          onBack={handleBack}
          backAriaLabel={tc('backToWorkspace')}
        />

        <div data-org-settings-body="" className="org-settings-layout-body">
          <SettingsLevelsNav level={level} />

          <SettingsReloadProvider onReload={reload}>
            <div className={isFullPage ? 'org-settings-layout-main settings-main-full' : 'org-settings-layout-main'}>
              <div
                className={
                  isFullPage ? 'org-settings-layout-content settings-content-full' : 'org-settings-layout-content'
                }
              >
                {page}
              </div>
            </div>
          </SettingsReloadProvider>
        </div>
      </div>
    </SettingsLayoutRoot>
  );
}
