'use client';

/**
 * The person's Master in this workspace's organisation: what it does now; Start (or pick its last
 * conversation up again), Stop, a new conversation; its agent beside it; and its write requests.
 *
 * A write (an API call, a git command) waits for an answer. Its card shows all that it does before the
 * buttons: the method, the path and the body, or the command and where it runs. The title is the
 * platform's; the reason is the agent's own words, in quotes. Approve runs it once, as the one who
 * approves it. An answered one says how it ended, and has its output.
 *
 * A "Needs you" item links here with `?master-request=<id>`: that request is shown first, marked.
 * A person with no Master here (no role in this Business workspace or at its organisation) sees why, not
 * an error, and still the write requests of their coordinators' Masters and those they may approve.
 */
import { Fragment, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { MoreHorizontal, RotateCcw } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { dateTime } from '@/i18n/format';
import { Button, buttonVariants } from '@/components/ui/button';
import { Fold } from '@/components/ui/fold';
import { Menu } from '@/components/ui/menu';
import { LoadError, Notice } from '@/components/ui/notice';
import { CommandText, RequestCard } from '@/components/ui/request-card';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { StateSign, STATE_TEXT } from '@/components/ui/state-sign';
import { toast } from '@/components/ui/toast';
import { useReadSessions } from '@/components/agent-session/use-read-sessions';
import { Since } from '@/components/work/since';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import { errorMessage } from '@/lib/work/api';
import { masterAction, masterBody, type CoordinatorsApi, type MasterRequest, type MasterState } from '@/lib/work/coordinators';
import { isPending, masterEnd, masterNow } from '@/lib/work/coordinator-words';
import type { RecipeOption } from '@/lib/work/types';
import { MasterFacts } from './master-facts';
import { ReasonDialog } from './reason-dialog';

export interface MasterPanelProps {
  workspaceId: string;
  api: CoordinatorsApi;
  /** Reads the Master's session: what it does, and what its agent works with. */
  sessionsApi: AgentSessionsApi;
  master: MasterState | 'none' | null;
  error: string | null;
  requests: readonly MasterRequest[] | null;
  requestsError?: string | null;
  focus: number | null;
  profiles: readonly RecipeOption[];
  providers?: Readonly<Record<string, string>>;
  projectNames: ReadonlyMap<number, string>;
  onMaster: (state: MasterState) => void;
  onAnswered: () => void;
  onRetry?: () => void;
}

export function MasterPanel({
  workspaceId,
  api,
  sessionsApi,
  master,
  error,
  requests,
  requestsError = null,
  focus,
  profiles,
  providers,
  projectNames,
  onMaster,
  onAnswered,
  onRetry = () => undefined,
}: MasterPanelProps) {
  const t = useTranslations('work.coordinators.master');
  const [busy, setBusy] = useState<string | null>(null);
  const [denying, setDenying] = useState<MasterRequest | null>(null);

  const own = master === null || master === 'none' ? null : master;
  const ids = own?.session_id ? [own.session_id] : [];
  const session = useReadSessions(sessionsApi, ids, own?.live ? ids : []).get(own?.session_id ?? '') ?? null;
  const sessionHref = (id: string) => `/workspace/${encodeURIComponent(workspaceId)}/agent-sessions/${encodeURIComponent(id)}`;

  const life = async (what: 'start' | 'new' | 'stop') => {
    setBusy(what);
    try {
      const call = what === 'start' ? api.startMaster : what === 'new' ? api.newMaster : api.stopMaster;
      onMaster(await call(workspaceId));
      toast.success(what === 'stop' ? t('stopped') : t('starting'));
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(null);
    }
  };
  const answer = async (request: MasterRequest, approve: boolean, comment?: string) => {
    setBusy(`request-${request.id}`);
    try {
      const done = approve
        ? await api.approveMaster(workspaceId, request.id, comment)
        : await api.denyMaster(workspaceId, request.id, comment);
      toast.success(approve ? t('requestApproved', { id: done.id }) : t('requestDenied', { id: done.id }));
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      // Also after an error: most often another answer came first.
      onAnswered();
      setBusy(null);
      setDenying(null);
    }
  };

  const named = (list: MasterRequest[]) => list.sort((a, b) => Number(b.id === focus) - Number(a.id === focus) || b.id - a.id);
  const open = named((requests ?? []).filter(isPending));
  const answered = named((requests ?? []).filter((request) => !isPending(request)));
  const now = own && masterNow(own, { asks: open.some((request) => request.yours && request.may_approve && request.master === 'Master'), session });
  const row = { workspaceId, api, focus, projectNames };

  return (
    <div className="work-coordinators-duo" data-testid="master-panel">
      <div className="work-coordinators-scroll">
        <div className="work-coordinators-form">
          {error && <LoadError onRetry={onRetry}>{error}</LoadError>}
          {master === null && !error && (
            <SkeletonGroup label={t('loading')}>
              <Skeleton className="h-14 w-full" />
            </SkeletonGroup>
          )}
          {master === 'none' && <Notice>{t('none')}</Notice>}
          {own && now && (
            <section className="work-coordinators-master" aria-label={t('title')}>
              <div className="work-coordinators-master-name">
                <StateSign state={now.sign} size={17} hidden />
                <div>
                  <h3>
                    {t('title')} <span className={now.sign === 'need' || now.sign === 'fail' ? STATE_TEXT[now.sign] : undefined}>· {now.words}</span>
                  </h3>
                  {now.reason && (
                    <p className={STATE_TEXT.fail} role="note">
                      {now.reason}
                    </p>
                  )}
                </div>
              </div>
              <div className="work-coordinators-answers">
                {own.session_id && (
                  <Link className={buttonVariants({ size: 'sm', variant: 'secondary' })} href={sessionHref(own.session_id)}>
                    {t('openSession')}
                  </Link>
                )}
                {own.live || own.starting ? (
                  <Button size="sm" variant="ghost" onClick={() => void life('stop')} disabled={busy !== null} data-testid="master-stop">
                    {t('stop')}
                  </Button>
                ) : (
                  <Button size="sm" onClick={() => void life('start')} disabled={busy !== null} data-testid="master-start">
                    {own.resumes ? t('startAgain') : t('start')}
                  </Button>
                )}
                <Menu
                  align="end"
                  testId="master-menu"
                  trigger={
                    <Button size="icon" variant="ghost" aria-label={t('actions')}>
                      <MoreHorizontal size={16} aria-hidden="true" />
                    </Button>
                  }
                  items={[
                    {
                      id: 'new',
                      label: t('newConversation'),
                      icon: <RotateCcw size={14} aria-hidden="true" />,
                      disabled: busy !== null,
                      onSelect: () => void life('new'),
                      testId: 'master-new',
                    },
                  ]}
                />
              </div>
              {own.notice && (
                <Notice className="basis-full">
                  <span data-testid="master-notice">{own.notice}</span>{' '}
                  {(own.kept_session_ids ?? []).map((id, index, all) => (
                    <Fragment key={id}>
                      <Link className="work-coordinators-link" href={sessionHref(id)}>
                        {all.length > 1 ? `${t('oldSession')} (${index + 1})` : t('oldSession')}
                      </Link>{' '}
                    </Fragment>
                  ))}
                </Notice>
              )}
            </section>
          )}

          {requestsError && <LoadError onRetry={onRetry}>{requestsError}</LoadError>}
          {(requests !== null || !requestsError) && (
            <section aria-label={t('open')} className="work-coordinators-section">
              <h3>{t('open')}</h3>
              {requests === null && (
                <SkeletonGroup label={t('loadingRequests')}>
                  <Skeleton className="h-28 w-full" />
                </SkeletonGroup>
              )}
              {requests !== null && open.length === 0 && <p className="work-coordinators-note">{t('noRequest')}</p>}
              {open.map((request) => (
                <OpenRequest
                  key={request.id}
                  {...row}
                  request={request}
                  busy={busy !== null}
                  onApprove={() => void answer(request, true)}
                  onDeny={() => setDenying(request)}
                />
              ))}
            </section>
          )}
          {requests !== null && (
            <section aria-label={t('answers')} className="work-coordinators-section">
              <h3>{t('answers')}</h3>
              {answered.length === 0 && <p className="work-coordinators-note">{t('noAnswer')}</p>}
              <ul>
                {answered.map((request) => (
                  <AnsweredRequest key={request.id} {...row} request={request} />
                ))}
              </ul>
            </section>
          )}
        </div>
      </div>
      {own && <MasterFacts master={own} session={session} profiles={profiles} providers={providers} projectNames={projectNames} />}
      {denying && (
        <ReasonDialog
          title={t('denyTitle', { id: denying.id })}
          label={t('why')}
          confirmLabel={t('deny')}
          busy={busy !== null}
          onConfirm={(comment) => void answer(denying, false, comment || undefined)}
          onCancel={() => setDenying(null)}
        />
      )}
    </div>
  );
}

interface RequestProps {
  request: MasterRequest;
  workspaceId: string;
  api: CoordinatorsApi;
  focus: number | null;
  projectNames: ReadonlyMap<number, string>;
}

/** Scrolls to the request that a link names, once. */
function useFocused<T extends HTMLElement>(named: boolean) {
  const ref = useRef<T>(null);
  useEffect(() => {
    if (named) ref.current?.scrollIntoView?.({ block: 'center' });
  }, [named]);
  return ref;
}

/** Its number, whose it is, and where a command runs. */
function useAbout(projectNames: ReadonlyMap<number, string>) {
  const t = useTranslations('work.coordinators.master');
  return ({ id, master, yours, person_name: name, action }: MasterRequest): string => {
    const projectId = action.kind === 'git' && typeof action.project_id === 'number' ? action.project_id : null;
    const project = projectId === null ? null : projectNames.get(projectId) ?? t('projectNumber', { id: projectId });
    return [
      t('request', { id }),
      master !== 'Master' && master,
      !yours && t('masterOf', { person: name ?? t('anotherPerson') }),
      project && (typeof action.task_id === 'number' ? t('runsOnTask', { project, id: action.task_id }) : t('runsInProject', { project })),
    ]
      .filter(Boolean)
      .join(' · ');
  };
}

function OpenRequest({ request, focus, projectNames, busy, onApprove, onDeny }: RequestProps & { busy: boolean; onApprove: () => void; onDeny: () => void }) {
  const t = useTranslations('work.coordinators.master');
  const format = useFormatter();
  const ref = useFocused<HTMLDivElement>(request.id === focus);
  const about = useAbout(projectNames);
  const { kind } = request.action;
  const body = masterBody(request.action);
  const buttons = (request.may_approve || request.may_decline) && (
    <>
      {request.may_approve && (
        <Button size="sm" onClick={onApprove} disabled={busy} data-testid="master-request-approve">
          {t('approve')}
        </Button>
      )}
      {request.may_decline && (
        <Button size="sm" variant="ghost" onClick={onDeny} disabled={busy} data-testid="master-request-deny">
          {t('deny')}
        </Button>
      )}
    </>
  );
  return (
    <div ref={ref}>
      <RequestCard
        tone={request.may_approve ? 'need' : 'wait'}
        title={kind === 'api' ? t('asks.api') : kind === 'git' ? t('asks.git') : t('asks.other')}
        reason={
          <>
            <span className="block">{about(request)}</span>
            {request.why && <span className="work-coordinators-why">“{request.why}”</span>}
          </>
        }
        actions={buttons || undefined}
        className="work-coordinators-card"
        data-marked={request.id === focus || undefined}
        data-testid={`master-request-${request.id}`}
      >
        {/* Whole: the person approves what they can read. The body has its own box, so that no path reads as a body. */}
        <CommandText data-testid="master-request-line">{masterAction(request.action)}</CommandText>
        {body && (
          <div className="grid gap-1">
            <p className="text-foreground/75">{t('body')}</p>
            <CommandText data-testid="master-request-body">{body}</CommandText>
          </div>
        )}
        <p className="text-foreground/75">
          {[
            request.expires_at && t('expires', { time: dateTime(format, request.expires_at) }),
            request.needs.length > 0 && t('needs', { what: request.needs.join(', ') }),
            !request.may_approve && t('notForYou'),
          ]
            .filter(Boolean)
            .join(' ')}
        </p>
      </RequestCard>
    </div>
  );
}

function AnsweredRequest({ request, workspaceId, api, focus, projectNames }: RequestProps) {
  const t = useTranslations('work.coordinators.master');
  const ref = useFocused<HTMLLIElement>(request.id === focus);
  const about = useAbout(projectNames);
  const [output, setOutput] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const sign = masterEnd(request);
  const readOutput = async () => {
    setError(null);
    try {
      setOutput((await api.masterOutput(workspaceId, request.id)).output);
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  const body = masterBody(request.action);
  const ended = [
    request.status !== null && t('answered', { status: request.status }),
    request.code !== null && t('code', { code: request.code }),
    request.error,
  ].filter(Boolean);
  return (
    <li ref={ref} className="work-coordinators-request" data-marked={request.id === focus || undefined} data-testid={`master-request-${request.id}`}>
      <StateSign state={sign} className="mt-[3px]" />
      <div className="work-coordinators-request-text">
        <div className="work-coordinators-request-head">
          <code dir="ltr">{masterAction(request.action)}</code>
          <span>{t('requestState', { state: sign === 'run' ? 'running' : request.state })}</span>
          <Since at={request.finished_at ?? request.decided_at ?? request.created_at} />
        </div>
        <span className="work-coordinators-from">{about(request)}</span>
        {request.why && (
          <p className="work-coordinators-why own-direction" dir="auto">
            “{request.why}”
          </p>
        )}
        {request.comment && (
          <p className="work-coordinators-why own-direction" dir="auto">
            {request.comment}
          </p>
        )}
        {ended.length > 0 && <p className={sign === 'fail' ? STATE_TEXT.fail : 'work-coordinators-note'}>{ended.join(' · ')}</p>}
        {body && (
          <Fold className="work-coordinators-fold" summary={t('showBody')}>
            <pre className="work-coordinators-output" dir="ltr">
              {body}
            </pre>
          </Fold>
        )}
        {request.has_output && (
          <Fold
            className="work-coordinators-fold"
            summary={t('showOutput')}
            onOpenChange={(opened) => {
              if (opened && output === null) void readOutput();
            }}
            data-testid="master-show-output"
          >
            {error ? (
              <LoadError onRetry={() => void readOutput()}>{error}</LoadError>
            ) : output === null ? (
              <Skeleton className="h-10 w-full" />
            ) : (
              <pre className="work-coordinators-output" dir="ltr" data-testid="master-output">
                {output || t('noOutput')}
              </pre>
            )}
          </Fold>
        )}
      </div>
    </li>
  );
}
