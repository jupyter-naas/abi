'use client';

import { useCallback, useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { BarChart3 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { useAnalyticsAccess } from '@/hooks/use-analytics-access';
import { OrganizationFilter, UserFilter, WorkspaceFilter } from './filters';
import { PeriodControl } from './period-control';
import {
  ALL,
  filteredTimeZone,
  initialAnalyticsFilters,
  keepInOrganization,
  keepUserInWorkspace,
  periodGranularity,
  scopeHasOrganizations,
  scopeHasWorkspaces,
  type AnalyticsFilters,
  type AnalyticsScope,
} from './scope';
import { ErrorBlock, LoadingBlock } from './states';
import { analyticsTabs, shownTab, type AnalyticsTab, type AnalyticsTabProps } from './tabs';
import { EventsTab } from './tabs/events-tab';
import { OverviewTab } from './tabs/overview-tab';
import { PagesTab } from './tabs/pages-tab';
import { SessionsTab } from './tabs/sessions-tab';
import { UsersTab } from './tabs/users-tab';
import { WorkspacesTab } from './tabs/workspaces-tab';
import { useAnalytics } from './use-analytics';
import type { UsersResponse, WorkspacesResponse } from './types';
import { EmptyState } from '@/components/ui/empty-state';
import { Checkbox } from '@/components/ui/checkbox';

// Chats (the conversations table, a conversation, its export) and one user's detail load on
// first open (#1609). The other tabs are under 1 kB each once compressed: a chunk of their
// own would cost a request on open and more than it saves.
const loading = () => <LoadingBlock />;
const ChatsTab = dynamic(() => import('./tabs/chats-tab').then((m) => m.ChatsTab), { loading });
const UserDetailTab = dynamic(() => import('./tabs/user-detail').then((m) => m.UserDetailTab), { loading });

/** The directories (members, workspaces) do not depend on the period: read once per scope. */
const DIRECTORY_FILTERS: AnalyticsFilters = initialAnalyticsFilters();

/**
 * Nexus Analytics of one scope, as a settings section: the platform (every organization), an
 * organization (its members across its workspaces) or a workspace (its members, in it). The
 * API resolves the scope; this shows what it answers, for the period and filters picked here.
 * Rendered inside that level's settings layout, it wears its theme (tokens only).
 */
export function AnalyticsSection({ scope }: { scope: AnalyticsScope }) {
  const t = useTranslations('analytics.section');
  const tTabs = useTranslations('analytics.tabs');
  const { status: accessStatus, access } = useAnalyticsAccess(scope, { refresh: true });
  const canRead = access?.can_read === true;
  // The charts start with the access read. A refusal replaces them once that read answers.
  const refused = accessStatus !== 'checking' && !canRead;

  const [filters, setFilters] = useState<AnalyticsFilters>(initialAnalyticsFilters);
  const [tab, setTab] = useState<AnalyticsTab>('overview');
  const hasWorkspaces = scopeHasWorkspaces(scope);
  const hasOrganizations = scopeHasOrganizations(scope);

  // A platform admin may count the platform admins too: off by default, and the
  // user list then offers them.
  const includeAdmins = access?.can_include_admins === true && filters.includeAdmins === true;
  const directoryFilters = useMemo(() => ({ ...DIRECTORY_FILTERS, includeAdmins }), [includeAdmins]);
  const users = useAnalytics<UsersResponse>(scope, '/users', directoryFilters, { skip: refused });
  const workspaces = useAnalytics<WorkspacesResponse>(scope, '/workspaces', directoryFilters, {
    skip: refused || !hasWorkspaces,
  });
  const directory = useMemo(() => users.data?.directory ?? [], [users.data]);
  const workspaceDirectory = useMemo(() => workspaces.data?.directory ?? [], [workspaces.data]);
  const organizations = workspaces.data?.organizations;
  const timeZone = filteredTimeZone(filters, workspaces.data, access?.timezone || 'UTC');
  // A picked organization narrows the workspaces and the users to its own; a picked
  // workspace, the users to its members.
  const workspaceOptions = useMemo(
    () =>
      filters.organizationId !== ALL
        ? workspaceDirectory.filter((w) => w.organization_id === filters.organizationId)
        : workspaceDirectory,
    [workspaceDirectory, filters.organizationId]
  );
  const userOptions = useMemo(
    () =>
      directory.filter(
        (u) =>
          (filters.organizationId === ALL || u.organization_ids?.includes(filters.organizationId)) &&
          (filters.workspaceId === ALL || u.workspace_ids.includes(filters.workspaceId))
      ),
    [directory, filters.organizationId, filters.workspaceId]
  );

  const userSelected = filters.userId !== ALL;
  const tabs = analyticsTabs(scope, { userSelected });
  const activeTab = shownTab(tab, tabs);

  const onUserPick = useCallback((userId: string) => {
    setFilters((f) => ({ ...f, userId }));
    setTab('overview');
  }, []);

  if (accessStatus === 'error' && !access) return <ErrorBlock message={t('accessFailed')} />;
  if (refused) {
    return (
      <EmptyState framed
        icon={<BarChart3 size={40} className="opacity-40" />}
        title={t('refusedTitle')}
        description={t('refusedDescription', { scope: scope.kind })}
      />
    );
  }

  const tabProps: AnalyticsTabProps = {
    scope,
    filters: { ...filters, includeAdmins },
    timeZone,
    granularity: periodGranularity(filters.period),
    onUserPick,
  };

  return (
    <div className="space-y-6 text-foreground">
      <div className="flex flex-wrap items-center gap-3">
        {hasOrganizations && (
          <OrganizationFilter
            value={filters.organizationId}
            onChange={(organizationId) =>
              setFilters((f) => keepInOrganization(f, organizationId, directory, workspaceDirectory))
            }
            organizations={organizations ?? []}
          />
        )}
        {hasWorkspaces && (
          <WorkspaceFilter
            value={filters.workspaceId}
            onChange={(workspaceId) => setFilters((f) => keepUserInWorkspace(f, workspaceId, directory))}
            workspaces={workspaceOptions}
            organizations={filters.organizationId === ALL ? organizations : undefined}
          />
        )}
        <UserFilter
          value={filters.userId}
          onChange={(userId) => setFilters((f) => ({ ...f, userId }))}
          users={userOptions}
        />
        <PeriodControl
          value={filters.period}
          onChange={(period) => setFilters((f) => ({ ...f, period }))}
          timeZone={timeZone}
        />
        {access?.can_include_admins === true && (
          <Checkbox
            checked={includeAdmins}
            onCheckedChange={(checked) =>
              setFilters((f) => ({
                ...f,
                includeAdmins: checked,
                // A picked admin is let go with the admins.
                userId: checked ? f.userId : ALL,
              }))
            }
            label={t('includeAdmins')}
            title={t('includeAdminsTitle')}
          />
        )}
      </div>

      <nav aria-label={t('views')} className="flex flex-wrap items-center gap-1 border-b border-border">
        {tabs.map((item) => (
          <button
            key={item.key}
            type="button"
            aria-current={activeTab === item.key ? 'page' : undefined}
            onClick={() => setTab(item.key)}
            className={cn(
              '-mb-px border-b-2 px-3 py-2 text-sm font-medium transition-colors',
              activeTab === item.key
                ? 'border-primary text-foreground'
                : 'border-transparent text-muted-foreground hover:text-foreground'
            )}
          >
            {tTabs(item.key)}
          </button>
        ))}
      </nav>

      {activeTab === 'overview' &&
        (userSelected ? (
          <UserDetailTab {...tabProps} onClear={() => setFilters((f) => ({ ...f, userId: ALL }))} />
        ) : (
          <OverviewTab {...tabProps} />
        ))}
      {activeTab === 'users' && <UsersTab {...tabProps} />}
      {activeTab === 'sessions' && <SessionsTab {...tabProps} />}
      {activeTab === 'pages' && <PagesTab {...tabProps} />}
      {activeTab === 'workspaces' && <WorkspacesTab {...tabProps} />}
      {activeTab === 'chats' && (
        <ChatsTab {...tabProps} canReadMessages={access?.can_read_conversations === true} directory={directory} />
      )}
      {activeTab === 'events' && <EventsTab {...tabProps} />}
    </div>
  );
}
