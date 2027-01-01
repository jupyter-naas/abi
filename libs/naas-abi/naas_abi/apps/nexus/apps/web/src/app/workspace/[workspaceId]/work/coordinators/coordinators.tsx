'use client';

/**
 * /workspace/<id>/work/coordinators: the signed-in person's coordinators panel, beside the board.
 *
 * - Mine: the person's coordinator of the organisation, of this Business workspace and of each project,
 *   with a switch (on asks for their consent first); beside the list, the chat of the one open
 *   (`?coordinator=<key>`, a thread with `&thread=<id>`). On a phone the list, then the chat on the full
 *   screen: with no `?coordinator=`, no chat opens, and nothing is marked as read.
 * - Requests: what their coordinators ask, the requests of other people that name them as an approver,
 *   and the answered ones of their own (`?request=<id>` shows one first: a "Needs you" link).
 * - Master: their Master, and its write requests (`?master-request=<id>`).
 * - Settings: Settings › Coordinators of the organisation, for its admins alone.
 *
 * Everything here is the person's own: nobody else reads their coordinators, chats or Master.
 * It stays up to date through the workspace's changes (`useCoordinators`): a second browser of
 * the same person shows each change. After a read that failed, the last copy stays.
 */
import { useEffect, useMemo, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Bot } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { EmptyState } from '@/components/ui/empty-state';
import { LoadError, Notice } from '@/components/ui/notice';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import { useReadSessions } from '@/components/agent-session/use-read-sessions';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { createAgentSessionsApi } from '@/lib/agent-sessions/api';
import { mayLeave } from '@/lib/leave-guard';
import { authFetch } from '@/stores/auth';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { useCoordinators } from '@/components/work/coordinators/use-coordinators';
import { useCoordinatorSwitch } from '@/components/work/coordinators/use-coordinator-switch';
import { CoordinatorList, coordinatorRow } from '@/components/work/coordinators/coordinator-list';
import { CoordinatorChat } from '@/components/work/coordinators/coordinator-chat';
import { RequestList } from '@/components/work/coordinators/request-list';
import { MasterPanel } from '@/components/work/coordinators/master-panel';
import { CoordinatorSettingsForm } from '@/components/work/coordinators/settings-form';
import { errorMessage } from '@/lib/work/api';
import { inOrder } from '@/lib/work/coordinator-words';
import {
  answeredRequests,
  approvalsForMe,
  myRequests,
  panelQueryString,
  parsePanelQuery,
  type Coordinator,
  type PanelQuery,
  type PanelTab,
} from '@/lib/work/coordinators';
import type { RecipeOption } from '@/lib/work/types';
import { workCoordinatorsPath } from '../lib/work-route';
import '../work.css';
import '@/components/agent-session/agent-session.css';
import './coordinators.css';

const NO_COORDINATORS: readonly Coordinator[] = [];
const sessionsOf = (list: readonly Coordinator[]) => list.flatMap((c) => (c.session_id ? [c.session_id] : []));

export default function WorkCoordinatorsRoute() {
  const t = useTranslations('work.coordinators.page');
  const tMaster = useTranslations('work.coordinators.master');
  const tWork = useTranslations('work');
  const tCommon = useTranslations('common');
  const router = useRouter();
  const phone = useIsMobile();
  const params = useSearchParams();
  const search = params?.toString() ?? '';
  const sessionsApi = useMemo(() => createAgentSessionsApi(authFetch), []);
  const query = useMemo(() => parsePanelQuery(search), [search]);
  const shared = useWorkspaceWork();
  const state = useCoordinators(shared);
  const workspaceId = shared?.workspaceId ?? null;
  const projectNames = useMemo(() => new Map((shared?.projects ?? []).map((p) => [p.id, p.name])), [shared?.projects]);
  const power = useCoordinatorSwitch(state.api, workspaceId, projectNames, state.noteCoordinator);
  const coordinators = state.coordinators ?? NO_COORDINATORS;
  const sessions = useReadSessions(sessionsApi, sessionsOf(coordinators), sessionsOf(coordinators.filter((c) => c.live)));

  // The agent profiles a person may choose for a coordinator: the workflow editor's.
  const [profiles, setProfiles] = useState<RecipeOption[]>([]);
  const [providers, setProviders] = useState<Record<string, string> | undefined>(undefined);
  const [profilesError, setProfilesError] = useState<string | null>(null);
  const [profileReads, setProfileReads] = useState(0);
  const workApi = shared?.api;
  useEffect(() => {
    if (!workApi || !workspaceId) return;
    const controller = new AbortController();
    workApi.workflowOptions(workspaceId, controller.signal).then(
      (options) => {
        if (controller.signal.aborted) return;
        setProfiles(options.profiles);
        setProviders(options.providers);
        setProfilesError(null);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setProfilesError(errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [workApi, workspaceId, profileReads]);

  if (!shared || !workspaceId) return null;
  const href = (next: Partial<PanelQuery>) => workCoordinatorsPath(workspaceId, panelQueryString({ ...query, ...next }));
  const navigate = (next: Partial<PanelQuery>) => router.replace(href(next), { scroll: false });

  const { api } = state;
  const named = coordinators.find((c) => c.key === query.coordinator) ?? null;
  // A chat that opens is read: a phone, which shows the list first, opens none by itself.
  const open = named ?? (phone ? null : coordinators.find((c) => c.enabled) ?? coordinators[0] ?? null);
  const requests = state.requests ?? [];
  const mine = inOrder(myRequests(requests));
  const approvals = inOrder(approvalsForMe(requests));
  const answered = answeredRequests(requests);
  const unread = coordinators.reduce((n, c) => n + c.unread, 0);
  const toAnswer = [...mine, ...approvals].filter((r) => r.may_approve).length;
  const pendingMaster = (state.masterRequests ?? []).filter((r) => r.state === 'pending' && r.may_approve).length;
  const tabs: TabItem<PanelTab>[] = [
    { id: 'mine', label: t('tabs.mine'), count: unread || undefined },
    { id: 'approvals', label: t('tabs.requests'), count: toAnswer || undefined },
    { id: 'master', label: tMaster('name'), count: pendingMaster || undefined },
    ...(state.canEditSettings ? [{ id: 'settings' as const, label: tCommon('settings') }] : []),
  ];
  const tab = query.tab === 'settings' && !state.canEditSettings ? 'mine' : query.tab;
  const noProfiles = profilesError && (
    <LoadError onRetry={() => setProfileReads((n) => n + 1)}>{t('profilesFailed', { error: profilesError })}</LoadError>
  );
  const lists = { workspaceId, focus: query.request, projectNames };

  return (
    <div className="work-page" data-testid="work-coordinators">
      <Header title={tWork('board.title')} subtitle={t('title')} />
      <PageHeader className="work-page-header" title={t('title')} description={t('description')} />
      <Tabs
        label={t('title')}
        items={tabs}
        value={tab}
        className="work-coordinators-views"
        // The settings can have changes that are not saved.
        onChange={(id) => mayLeave(() => navigate({ tab: id }))}
      />
      {tab === 'mine' && (
        <div className="work-coordinators-duo">
          <div className="work-coordinators-side">
            {state.coordinatorsError && <LoadError onRetry={() => state.reload({ coordinators: true })}>{state.coordinatorsError}</LoadError>}
            {noProfiles}
            {state.coordinators === null && !state.coordinatorsError && (
              <SkeletonGroup label={t('loading')}>
                {[0, 1, 2, 3].map((row) => (
                  <Skeleton key={row} className="h-14 w-full" />
                ))}
              </SkeletonGroup>
            )}
            {state.coordinators !== null && coordinators.length === 0 && (
              <EmptyState icon={<Bot size={28} aria-hidden="true" />} title={t('empty')} description={t('emptyHint')} />
            )}
            {coordinators.length > 0 && (
              <CoordinatorList
                coordinators={coordinators}
                requests={requests}
                sessions={sessions}
                projectNames={projectNames}
                openKey={open?.key ?? null}
                power={power}
                onOpen={(key) => navigate({ coordinator: key, thread: null })}
              />
            )}
          </div>
          {api && open && (
            <CoordinatorChat
              key={open.key}
              workspaceId={workspaceId}
              api={api}
              sessionsApi={sessionsApi}
              coordinator={open}
              requests={requests}
              sessions={sessions}
              profiles={profiles}
              providers={providers}
              projectNames={projectNames}
              threadId={query.coordinator === open.key ? query.thread : null}
              turn={state.chatTurn}
              phone={phone}
              requestsHref={href({ tab: 'approvals' })}
              power={power}
              onBack={() => {
                navigate({ coordinator: null, thread: null });
                requestAnimationFrame(() => coordinatorRow(open.key)?.focus());
              }}
              onThread={(thread) => navigate({ coordinator: open.key, thread })}
              onChanged={state.noteCoordinator}
              onSettled={() => state.reload({ requests: true, coordinators: true, chat: true })}
            />
          )}
          {power.dialog}
        </div>
      )}
      {tab === 'approvals' && api && (
        <div className="work-coordinators-scroll">
          <div className="work-coordinators-form">
            {state.requestsError && <LoadError onRetry={() => state.reload({ requests: true })}>{state.requestsError}</LoadError>}
            {state.requests === null && !state.requestsError && (
              <SkeletonGroup label={t('loadingRequests')}>
                {[0, 1, 2].map((row) => (
                  <Skeleton key={row} className="h-20 w-full" />
                ))}
              </SkeletonGroup>
            )}
            {state.requests !== null && (
              <>
                {query.request !== null && ![...mine, ...approvals, ...answered].some((r) => r.id === query.request) && (
                  <Notice>{t('requestSettled', { request: query.request })}</Notice>
                )}
                <RequestList
                  {...lists}
                  api={api}
                  requests={mine}
                  label={t('myRequests')}
                  empty={t('noRequest')}
                  onSettled={() => state.reload({ requests: true, coordinators: true })}
                />
                <RequestList
                  {...lists}
                  api={api}
                  requests={approvals}
                  label={t('approvals')}
                  empty={t('noApproval')}
                  onSettled={() => state.reload({ requests: true })}
                />
                <RequestList
                  {...lists}
                  api={api}
                  requests={answered}
                  label={t('answered')}
                  empty={t('noAnswered')}
                  onSettled={() => undefined}
                />
              </>
            )}
          </div>
        </div>
      )}
      {tab === 'master' && api && (
        <>
          {query.masterRequest !== null && state.masterRequests !== null && !state.masterRequests.some((r) => r.id === query.masterRequest) && (
            <div className="work-coordinators-notices">
              <Notice>{tMaster('settled', { request: query.masterRequest })}</Notice>
            </div>
          )}
          <MasterPanel
            workspaceId={workspaceId}
            api={api}
            sessionsApi={sessionsApi}
            master={state.master}
            error={state.masterError}
            requests={state.masterRequests}
            requestsError={state.masterRequestsError}
            focus={query.masterRequest}
            profiles={profiles}
            providers={providers}
            projectNames={projectNames}
            onMaster={state.noteMaster}
            onAnswered={() => state.reload({ masterRequests: true })}
            onRetry={() => state.reload({ master: true, masterRequests: true })}
          />
        </>
      )}
      {tab === 'settings' && api && state.canEditSettings && (
        <div className="work-coordinators-scroll">
          <div className="work-coordinators-form">
            {noProfiles}
            <CoordinatorSettingsForm workspaceId={workspaceId} api={api} profiles={profiles} projects={shared.projects ?? []} />
          </div>
        </div>
      )}
    </div>
  );
}
