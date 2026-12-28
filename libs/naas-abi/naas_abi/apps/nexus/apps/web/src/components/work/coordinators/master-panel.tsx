'use client';

/**
 * The person's Master in this workspace's organisation: its state; Start (or pick its last
 * conversation up again), New (a new conversation), Stop; and its write requests. A Master's
 * write (an API call, a git command) waits for an answer: Approve runs it once, as the one who
 * approves it; Deny refuses it. Each answered request shows how it ended, and its output.
 *
 * A "Needs you" item links here with `?master-request=<id>`: that request is shown first, marked.
 * A person with no Master here (no role in this Business workspace or at its organisation) sees why, not
 * an error, and still the write requests of their coordinators' Masters and those they may approve.
 */
import { Fragment, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { Check, Play, RotateCcw, Square, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { useReadSessions } from '@/components/agent-session/use-read-sessions';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import { errorMessage } from '@/lib/work/api';
import { masterAction, masterState, type CoordinatorsApi, type MasterRequest, type MasterState } from '@/lib/work/coordinators';
import type { RecipeOption } from '@/lib/work/types';
import { AgentRecipe } from './agent-recipe';
import { StateBadge } from './coordinator-list';
import { ReasonDialog } from './reason-dialog';

export function MasterPanel({
  workspaceId,
  api,
  sessionsApi,
  master,
  error,
  requests,
  focus,
  profiles,
  providers,
  projectNames,
  onMaster,
  onAnswered,
}: {
  workspaceId: string;
  api: CoordinatorsApi;
  /** Reads the Master's session, for what its agent works with. */
  sessionsApi: AgentSessionsApi;
  master: MasterState | 'none' | null;
  error: string | null;
  requests: readonly MasterRequest[] | null;
  focus: number | null;
  profiles: readonly RecipeOption[];
  providers?: Readonly<Record<string, string>>;
  projectNames: ReadonlyMap<number, string>;
  onMaster: (state: MasterState) => void;
  onAnswered: () => void;
}) {
  const t = useTranslations('work.coordinators.master');
  const tCommon = useTranslations('common');
  const [busy, setBusy] = useState<string | null>(null);
  const [denying, setDenying] = useState<MasterRequest | null>(null);
  const [outputs, setOutputs] = useState<Record<number, string>>({});
  const focused = useRef<HTMLLIElement>(null);
  useEffect(() => {
    focused.current?.scrollIntoView?.({ block: 'nearest' });
  }, [focus, requests?.length]);

  const session = master !== null && master !== 'none' && master.session_id ? [master.session_id] : [];
  const read = useReadSessions(sessionsApi, session, master !== null && master !== 'none' && master.live ? session : []);

  if (error) return <Notice tone="error">{error}</Notice>;
  if (master === null) return <Loading label={t('loading')} />;

  const view = master === 'none' ? null : masterState(master);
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
      onAnswered();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(null);
      setDenying(null);
    }
  };
  const readOutput = async (request: MasterRequest) => {
    try {
      const found = await api.masterOutput(workspaceId, request.id);
      setOutputs((kept) => ({ ...kept, [request.id]: found.output }));
    } catch (err) {
      toast.error(errorMessage(err));
    }
  };
  const shown = [...(requests ?? [])].sort((a, b) => Number(b.id === focus) - Number(a.id === focus) || b.id - a.id);

  return (
    <div className="space-y-4" data-testid="master-panel">
      {master === 'none' || view === null ? (
        <Notice>
          {t('none')}
        </Notice>
      ) : (
      <section className="work-coordinators-row" aria-label={t('title')}>
        <div className="work-coordinators-row-main">
          <div className="min-w-0 flex-1">
            <span className="work-coordinators-title">{t('title')}</span>
            <span className="work-coordinators-meta">
              {master.provider ? (
                <AgentRecipe
                  sessionId={master.session_id}
                  sessions={read}
                  recipe={{ provider: master.provider, model: master.model, effort: master.effort }}
                  profiles={profiles}
                  providers={providers}
                />
              ) : (
                t('defaultProfile')
              )}
              {master.project_id !== null
                ? ` · ${t('runsIn', { project: projectNames.get(master.project_id) ?? t('projectNumber', { id: master.project_id }) })}`
                : ''}
            </span>
            {view.reason && (
              <span className="work-coordinators-reason" role="note">
                {view.reason}
              </span>
            )}
          </div>
          <StateBadge view={view} />
        </div>
        {master.notice && (
          <Notice>
            <span data-testid="master-notice">{master.notice}</span>{' '}
            {(master.kept_session_ids ?? []).map((id, index, all) => (
              <Fragment key={id}>
                <Link
                  className="work-coordinators-link"
                  href={`/workspace/${encodeURIComponent(workspaceId)}/agent-sessions/${encodeURIComponent(id)}`}
                >
                  {all.length > 1 ? `${t('oldSession')} (${index + 1})` : t('oldSession')}
                </Link>{' '}
              </Fragment>
            ))}
          </Notice>
        )}
        <div className="work-coordinators-row-actions">
          {!master.live && !master.starting && (
            <Button size="sm" onClick={() => void life('start')} disabled={busy !== null} data-testid="master-start">
              <Play size={14} aria-hidden="true" />
              {master.resumes ? t('startAgain') : t('start')}
            </Button>
          )}
          <Button size="sm" variant="secondary" onClick={() => void life('new')} disabled={busy !== null} data-testid="master-new">
            <RotateCcw size={14} aria-hidden="true" />
            {tCommon('new')}
          </Button>
          {(master.live || master.starting) && (
            <Button size="sm" variant="secondary" onClick={() => void life('stop')} disabled={busy !== null} data-testid="master-stop">
              <Square size={14} aria-hidden="true" />
              {t('stop')}
            </Button>
          )}
          {master.session_id && (
            <Link className="work-coordinators-link" href={`/workspace/${encodeURIComponent(workspaceId)}/agent-sessions/${encodeURIComponent(master.session_id)}`}>
              {t('openSession')}
            </Link>
          )}
        </div>
      </section>
      )}

      <section aria-label={t('itsRequests')} className="work-coordinators-section">
        <h3 className="work-coordinators-section-title">{t('requests')}</h3>
        {requests === null && <Loading label={t('loadingRequests')} />}
        {requests?.length === 0 && <p className="work-coordinators-meta">{t('noRequest')}</p>}
        <ul className="work-coordinators-list">
          {shown.map((request) => (
            <li
              key={request.id}
              ref={request.id === focus ? focused : undefined}
              className="work-coordinators-row"
              data-open={request.id === focus || undefined}
              data-testid={`master-request-${request.id}`}
            >
              <div className="work-coordinators-row-main">
                <div className="min-w-0 flex-1">
                  <code className="work-coordinators-code">{masterAction(request.action)}</code>
                  {request.why && <p className="work-coordinators-reason-text">“{request.why}”</p>}
                  <span className="work-coordinators-meta">
                    {t('request', { id: request.id })}
                    {request.master !== 'Master' ? ` · ${request.master}` : ''}
                    {request.yours ? '' : ` · ${t('masterOf', { person: request.person_name ?? t('anotherPerson') })}`}
                    {request.needs.length > 0 ? ` · ${t('needs', { what: request.needs.join(', ') })}` : ''}
                    {request.status !== null ? ` · ${t('answered', { status: request.status })}` : ''}
                    {request.error ? ` · ${request.error}` : ''}
                    {request.comment ? ` · “${request.comment}”` : ''}
                  </span>
                  {outputs[request.id] !== undefined && (
                    <pre className="work-coordinators-output" data-testid="master-output">
                      {outputs[request.id] || t('noOutput')}
                    </pre>
                  )}
                </div>
                <Badge variant={request.state === 'pending' ? 'warning' : 'outline'}>{t('requestState', { state: request.state })}</Badge>
              </div>
              <div className="work-coordinators-row-actions">
                {request.state === 'pending' && request.may_approve && (
                  <Button
                    size="sm"
                    onClick={() => void answer(request, true)}
                    disabled={busy !== null}
                    data-testid="master-request-approve"
                  >
                    <Check size={14} aria-hidden="true" />
                    {t('approve')}
                  </Button>
                )}
                {request.state === 'pending' && request.may_decline && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => setDenying(request)}
                    disabled={busy !== null}
                    data-testid="master-request-deny"
                  >
                    <X size={14} aria-hidden="true" />
                    {t('deny')}
                  </Button>
                )}
                {request.has_output && outputs[request.id] === undefined && (
                  <Button size="sm" variant="ghost" onClick={() => void readOutput(request)}>
                    {t('showOutput')}
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      </section>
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
