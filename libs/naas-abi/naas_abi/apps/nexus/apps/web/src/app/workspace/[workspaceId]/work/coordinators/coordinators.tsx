'use client';

/**
 * /workspace/<id>/work/coordinators: the signed-in person's coordinators panel, beside the board.
 *
 * - My coordinators: the person's coordinator of the organisation, of this Business workspace
 *   and of each project, each switched on (with their consent) or off, its profile and its
 *   state; and the chat of the one open (`?coordinator=<key>`, a thread with `&thread=<id>`).
 * - Requests: their coordinators' requests, and "Approvals for me", the requests of other
 *   people that name them as an approver (`?request=<id>` opens one: a "Needs you" link).
 * - Master: their Master, and its write requests (`?master-request=<id>`).
 * - Settings: Settings › Coordinators of the organisation, for its admins alone.
 *
 * Everything here is the person's own: nobody else reads their coordinators, chats or Master.
 * It stays up to date through the workspace's changes (`useCoordinators`): a second browser of
 * the same person shows each change.
 */
import { useEffect, useMemo, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Bot } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import { createAgentSessionsApi } from '@/lib/agent-sessions/api';
import { authFetch } from '@/stores/auth';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { useCoordinators } from '@/components/work/coordinators/use-coordinators';
import { CoordinatorList } from '@/components/work/coordinators/coordinator-list';
import { CoordinatorChat } from '@/components/work/coordinators/coordinator-chat';
import { RequestList } from '@/components/work/coordinators/request-list';
import { MasterPanel } from '@/components/work/coordinators/master-panel';
import { CoordinatorSettingsForm } from '@/components/work/coordinators/settings-form';
import {
  approvalsForMe,
  coordinatorTitle,
  myRequests,
  panelQueryString,
  parsePanelQuery,
  type PanelQuery,
  type PanelTab,
} from '@/lib/work/coordinators';
import type { RecipeOption } from '@/lib/work/types';
import { workCoordinatorsPath } from '../lib/work-route';
import '../work.css';
import './coordinators.css';

export default function WorkCoordinatorsRoute() {
  const t = useTranslations('work.coordinators.page');
  const tWork = useTranslations('work');
  const tCommon = useTranslations('common');
  const router = useRouter();
  const params = useSearchParams();
  const search = params?.toString() ?? '';
  const sessionsApi = useMemo(() => createAgentSessionsApi(authFetch), []);
  const query = useMemo(() => parsePanelQuery(search), [search]);
  const shared = useWorkspaceWork();
  const state = useCoordinators(shared);
  const workspaceId = shared?.workspaceId ?? null;
  const [profiles, setProfiles] = useState<RecipeOption[]>([]);
  const [providers, setProviders] = useState<Record<string, string> | undefined>(undefined);
  const projectNames = useMemo(() => new Map((shared?.projects ?? []).map((p) => [p.id, p.name])), [shared?.projects]);

  // The agent profiles a person may choose for a coordinator: the workflow editor's.
  useEffect(() => {
    if (!shared) return;
    const controller = new AbortController();
    shared.api.workflowOptions(shared.workspaceId, controller.signal).then(
      (options) => {
        if (controller.signal.aborted) return;
        setProfiles(options.profiles);
        setProviders(options.providers);
      },
      () => undefined,
    );
    return () => controller.abort();
  }, [shared]);

  const navigate = (next: Partial<PanelQuery>) => {
    if (!workspaceId) return;
    router.replace(workCoordinatorsPath(workspaceId, panelQueryString({ ...query, ...next })), { scroll: false });
  };

  if (!shared || !workspaceId) return null;
  const { api, coordinators } = state;
  const open =
    (coordinators ?? []).find((c) => c.key === query.coordinator) ??
    (coordinators ?? []).find((c) => c.enabled) ??
    (coordinators ?? [])[0] ??
    null;
  const mine = myRequests(state.requests ?? []);
  const approvals = approvalsForMe(state.requests ?? []);
  const unread = (coordinators ?? []).reduce((n, c) => n + c.unread, 0);
  const pendingMaster = (state.masterRequests ?? []).filter((r) => r.state === 'pending' && r.may_approve).length;
  const tabs: TabItem<PanelTab>[] = [
    { id: 'mine', label: t('tabs.mine'), count: unread || undefined },
    { id: 'approvals', label: t('tabs.requests'), count: mine.length + approvals.length || undefined },
    { id: 'master', label: t('tabs.master'), count: pendingMaster || undefined },
    ...(state.canEditSettings ? [{ id: 'settings' as const, label: tCommon('settings') }] : []),
  ];
  const tab = query.tab === 'settings' && !state.canEditSettings ? 'mine' : query.tab;

  return (
    <div className="work-page" data-testid="work-coordinators">
      <Header title={tWork('board.title')} subtitle={t('title')} />
      <PageHeader
        className="work-page-header"
        title={t('title')}
        description={t('description')}
      />
      <div className="work-page-body">
        <Tabs label={t('title')} items={tabs} value={tab} onChange={(id) => navigate({ tab: id })} />
        {tab === 'mine' && (
          <div className="work-coordinators-mine">
            <div className="work-coordinators-column">
              {state.coordinatorsError && <Notice tone="error">{state.coordinatorsError}</Notice>}
              {coordinators === null && !state.coordinatorsError && <Loading label={t('loading')} />}
              {coordinators !== null && coordinators.length === 0 && (
                <EmptyState
                  framed
                  icon={<Bot size={28} aria-hidden="true" />}
                  title={t('empty')}
                  description={t('emptyHint')}
                />
              )}
              {api && coordinators && coordinators.length > 0 && (
                <CoordinatorList
                  workspaceId={workspaceId}
                  api={api}
                  sessionsApi={sessionsApi}
                  coordinators={coordinators}
                  profiles={profiles}
                  providers={providers}
                  projectNames={projectNames}
                  openKey={open?.key ?? null}
                  onOpen={(key) => navigate({ coordinator: key, thread: null })}
                  onChanged={state.noteCoordinator}
                />
              )}
            </div>
            <div className="work-coordinators-column">
              {api && open && (
                <CoordinatorChat
                  key={open.key}
                  workspaceId={workspaceId}
                  api={api}
                  coordinator={open}
                  title={coordinatorTitle(open, projectNames)}
                  threadId={query.coordinator === open.key ? query.thread : null}
                  turn={state.chatTurn}
                  onThread={(thread) => navigate({ coordinator: open.key, thread })}
                  onChanged={state.noteCoordinator}
                />
              )}
            </div>
          </div>
        )}
        {tab === 'approvals' && api && (
          <div className="space-y-6">
            {state.requestsError && <Notice tone="error">{state.requestsError}</Notice>}
            {state.requests === null && !state.requestsError && <Loading label={t('loadingRequests')} />}
            {state.requests !== null && (
              <>
                <RequestList
                  workspaceId={workspaceId}
                  api={api}
                  requests={mine}
                  label={t('myRequests')}
                  empty={t('noRequest')}
                  focus={query.request}
                  projectNames={projectNames}
                  onSettled={() => state.reload({ requests: true, coordinators: true })}
                />
                <RequestList
                  workspaceId={workspaceId}
                  api={api}
                  requests={approvals}
                  label={t('approvals')}
                  empty={t('noApproval')}
                  focus={query.request}
                  projectNames={projectNames}
                  onSettled={() => state.reload({ requests: true })}
                />
                {query.request !== null && !(state.requests ?? []).some((r) => r.id === query.request) && (
                  <Notice>{t('requestSettled', { request: query.request })}</Notice>
                )}
              </>
            )}
          </div>
        )}
        {tab === 'master' && api && (
          <>
            <MasterPanel
              workspaceId={workspaceId}
              api={api}
              sessionsApi={sessionsApi}
              master={state.master}
              error={state.masterError}
              requests={state.masterRequests}
              focus={query.masterRequest}
              profiles={profiles}
              providers={providers}
              projectNames={projectNames}
              onMaster={state.noteMaster}
              onAnswered={() => state.reload({ masterRequests: true })}
            />
            {query.masterRequest !== null &&
              state.masterRequests !== null &&
              !state.masterRequests.some((r) => r.id === query.masterRequest) && (
                <Notice>{t('masterSettled', { request: query.masterRequest })}</Notice>
              )}
          </>
        )}
        {tab === 'settings' && api && state.canEditSettings && (
          <CoordinatorSettingsForm workspaceId={workspaceId} api={api} profiles={profiles} projects={shared.projects ?? []} />
        )}
      </div>
    </div>
  );
}
