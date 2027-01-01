'use client';

/**
 * One agent session: its header (what happens now, Take over, Stop, ⋯), its text, live, its facts
 * beside the text (`session-facts.tsx`), and the message box (`session-composer.tsx`). `readOnly`
 * shows the same session with no write control (no box, no buttons on the cards, no Stop, no menu): a
 * page that shows another person's run uses it.
 *
 * `events` follows another stream of the session's events (a work run's), with no read of the
 * session: the view is then read only, with the source's title.
 *
 * The facts have a column of their own where the view is wide enough; else they open in a dialog from
 * the line "model · effort" (a phone, the panel of a task).
 *
 * Terminal takeover: when the session's profile has a TUI, "Take over" runs it in place of the
 * agent (during a turn after a confirm: the turn is cancelled). While the session is `taken_over` the
 * terminal has the place of the text, which is its second tab; "Give back" starts the agent again, and
 * the TUI's turns come in the text marked "From the terminal".
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { ArrowDown, ChevronDown, MoreHorizontal, PanelRight, Square, SquareTerminal, Undo2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { formatter } from '@/i18n/format';
import { msg, type Message } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { Notice } from '@/components/ui/notice';
import { SideSheet } from '@/components/ui/side-sheet';
import { Spinner } from '@/components/ui/spinner';
import { StateSign } from '@/components/ui/state-sign';
import { Tabs } from '@/components/ui/tabs';
import { toast } from '@/components/ui/toast';
import { useAuthStore } from '@/stores/auth';
import { workTaskPath } from '@/app/workspace/[workspaceId]/work/lib/work-route';
import { isApiError, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import { failuresOf, wayOn } from '@/lib/agent-sessions/failure';
import { lastEnd, openRequests } from '@/lib/agent-sessions/reducer';
import { placementText } from '@/lib/agent-sessions/run-on';
import { loginText, usageWaitText } from '@/lib/agent-sessions/credential';
import { stoppedNote } from '@/lib/agent-sessions/stop-note';
import { listLogins, ORGANISATION, type LoginList } from '@/lib/agent-logins';
import { useFeature } from '@/hooks/use-feature';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useLoginsOffered } from '@/hooks/use-logins-offered';
import { happeningOf, happensSentence, sessionTitle, signOf } from '@/lib/agent-sessions/list-model';
import { effortWords, modelWords, UNKNOWN } from '@/lib/agent-sessions/settings';
import { terminalEndLabel } from '@/lib/agent-sessions/terminal-socket';
import type { AgentSession, AnswerInput, ContentBlock, SessionState } from '@/lib/agent-sessions/types';
import { pullTitle } from '@/lib/agent-sessions/work-branch';
import type { SessionAccessRights } from '@/lib/agent-sessions/sandbox-policy';
import type { SendAccessAnswer } from './request-cards';
import { useAgentSession, type SessionEventSource } from './use-agent-session';
import { SessionBranch } from './session-branch';
import { SessionComposer, type SendResult } from './session-composer';
import { SessionFacts } from './session-facts';
import { SessionLoading } from './session-loading';
import { SessionStarting } from './session-starting';
import { SessionTimeline, type FailureActions } from './session-timeline';
import { TerminalPanel } from './terminal-panel';
import { useSessionTask } from './use-session-task';
import { useWide } from './use-wide';
import './agent-session.css';

/** How near the bottom (px) still counts as "at the bottom": the text follows. */
const FOLLOW_SLACK_PX = 48;
/** The view's width (px) from which the facts have a column beside the text. */
const FACTS_WIDTH = 860;
/** The person's choice to close the facts, kept in this browser. */
const FACTS_KEY = 'agent-session-facts';

const COMPOSER_OFF: readonly SessionState[] = ['starting', 'running', 'waiting', 'taken_over'];
const CAN_STOP: readonly SessionState[] = ['running', 'waiting'];
/** The states a takeover starts from (`running` with a confirm: the turn is cancelled). */
const CAN_TAKE_OVER: readonly SessionState[] = ['idle', 'stopped', 'waiting', 'running'];
const ENDED: readonly SessionState[] = ['closed', 'failed'];

function useFactsOpen(): [boolean, (open: boolean) => void] {
  const [open, setOpen] = useState(() => {
    try {
      return window.localStorage.getItem(FACTS_KEY) !== 'closed';
    } catch {
      return true;
    }
  });
  return [
    open,
    (next) => {
      setOpen(next);
      try {
        window.localStorage.setItem(FACTS_KEY, next ? 'open' : 'closed');
      } catch {
        // A browser that keeps nothing: the choice holds for this page.
      }
    },
  ];
}

const clock = (at: string) => (Number.isNaN(Date.parse(at)) ? null : formatter().dateTime(new Date(at), { hour: 'numeric', minute: '2-digit' }));

export function AgentSessionView({
  sessionId,
  api,
  readOnly = false,
  profileName,
  hasTerminal,
  listHref,
  newSessionHref,
  titleInShell = false,
  me,
  onSessionChange,
  events,
}: {
  sessionId: string;
  api: AgentSessionsApi;
  /** No write control: no message box, no buttons on the cards, no Stop, no menu. */
  readOnly?: boolean;
  /** The name of the session's profile, when the caller knows it. */
  profileName?: (profileId: string) => string | undefined;
  /** Whether the profile's program has a TUI (a session of it can be taken over). */
  hasTerminal?: (profileId: string) => boolean | undefined;
  /** Where "not found" leads back to. */
  listHref?: string;
  /** Where a new session starts, after one that did not. */
  newSessionHref?: string;
  /** On a phone the shell's top bar has the title: the page does not say it again. */
  titleInShell?: boolean;
  /**
   * The reader's id, as the session names its owner. The page says "your" only to the owner: an
   * administrator may open the session of another person. Not known: it says it to nobody.
   */
  me?: string | null;
  /** The session as read, after each change of its state. */
  onSessionChange?: (session: AgentSession) => void;
  /** Another stream of its events (a work run's): read only, and the session is not read. */
  events?: SessionEventSource;
}) {
  const t = useTranslations('agentSessions.view');
  const tHeader = useTranslations('agentSessions.header');
  const tFacts = useTranslations('agentSessions.facts');
  const tCommon = useTranslations('common');
  const { session, view, error, follow, refresh } = useAgentSession(sessionId, api, onSessionChange, events);
  const viewOnly = readOnly || events !== undefined;
  const mine = session !== null && session.owner === me;
  const currentUserId = useAuthStore((s) => s.user?.id ?? null);
  const codeOffered = useFeature('code');
  const phone = useIsMobile();
  const root = useRef<HTMLDivElement>(null);
  const wide = useWide(root, FACTS_WIDTH, session !== null || events !== undefined) && !phone;
  const [factsOpen, setFactsOpen] = useFactsOpen();
  const [factsDialog, setFactsDialog] = useState(false);
  const [terminalTab, setTerminalTab] = useState<'terminal' | 'conversation'>('terminal');
  const [stopping, setStopping] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const [closing, setClosing] = useState(false);
  const [confirmTakeOver, setConfirmTakeOver] = useState(false);
  const [takingOver, setTakingOver] = useState(false);
  const [givingBack, setGivingBack] = useState(false);
  // Why this tab's terminal ended, while it is not taken over again.
  const [terminalEnd, setTerminalEnd] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const [following, setFollowing] = useState(true);
  const [newBelow, setNewBelow] = useState(false);

  const state: SessionState | null = view.state ?? session?.state ?? null;

  // -- what its agent runs on: a login's name comes from the person's own list --------------
  const loginsOffered = useLoginsOffered();
  const [logins, setLogins] = useState<LoginList | null>(null);
  const credential = session?.credential ?? null;
  const onLogin = credential !== null && credential !== ORGANISATION;
  useEffect(() => {
    if (!loginsOffered || !onLogin || viewOnly) return;
    let live = true;
    // Cannot be read: the page says "one of your logins".
    listLogins().then(
      (list) => {
        if (live) setLogins(list);
      },
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [loginsOffered, onLogin, credential, viewOnly]);

  // -- the timeline follows new events while the person is at the bottom ------------------
  const onScroll = useCallback(() => {
    const node = scroller.current;
    if (!node) return;
    const atBottom = node.scrollHeight - node.scrollTop - node.clientHeight <= FOLLOW_SLACK_PX;
    setFollowing(atBottom);
    if (atBottom) setNewBelow(false);
  }, []);

  useLayoutEffect(() => {
    const node = scroller.current;
    if (!node) return;
    if (following) node.scrollTop = node.scrollHeight;
    else if (view.lastSeq > 0) setNewBelow(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view]);

  const toBottom = useCallback(() => {
    const node = scroller.current;
    if (node) node.scrollTop = node.scrollHeight;
    setFollowing(true);
    setNewBelow(false);
  }, []);
  // Each time the conversation comes on the page (also beside a terminal), it opens at its end.
  const openAtEnd = useCallback(
    (node: HTMLDivElement | null) => {
      scroller.current = node;
      if (node) toBottom();
    },
    [toBottom],
  );

  // -- actions ------------------------------------------------------------------------
  const report = useCallback(
    (err: unknown, fallback: Message) => {
      if (isApiError(err, 'turn_running')) {
        toast({ tone: 'error', title: t('turnRuns'), detail: t('turnRunsDetail') });
        void refresh();
      } else if (isApiError(err, 'capacity')) {
        toast({ tone: 'error', title: t('noSlot') });
      } else if (isApiError(err)) {
        toast({ tone: 'error', title: fallback, detail: err.message });
      } else {
        toast({ tone: 'error', title: fallback });
      }
    },
    [refresh, t],
  );

  const sendAnswer = useCallback(
    async (requestId: string, answer: AnswerInput): Promise<boolean> => {
      try {
        await api.answer(sessionId, requestId, answer);
        return true;
      } catch (err) {
        if (isApiError(err, 'request_not_open')) {
          // Answered or closed already: its answer event shows soon.
          toast({ tone: 'info', title: t('answeredAlready') });
          return true;
        }
        report(err, msg('agentSessions.view.answerNotSent'));
        return false;
      }
    },
    [api, report, sessionId, t],
  );

  // -- access requests: what the caller may answer, read once the session has one ----------
  // A read that fails leaves it unknown (no button): the next access request reads it again.
  const accessRequestCount = useMemo(
    () => Object.values(view.requests).filter((request) => request.kind === 'access').length,
    [view.requests],
  );
  const [accessRights, setAccessRights] = useState<SessionAccessRights | null>(null);
  useEffect(() => {
    // A read-only view (or another source's events) reads no rights: the caller may not own the session.
    if (accessRequestCount === 0 || viewOnly || accessRights !== null) return;
    let live = true;
    api
      .accessRights(sessionId)
      .then((rights) => live && setAccessRights(rights))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [api, sessionId, accessRequestCount, viewOnly, accessRights]);

  // The name of the machine the session runs on (the owner reads it; for another viewer, no name).
  const placementMachine = view.placement?.machineId ?? null;
  const [machineName, setMachineName] = useState<string | null>(null);
  useEffect(() => {
    setMachineName(null);
    if (!placementMachine) return;
    const controller = new AbortController();
    api
      .machine(placementMachine, controller.signal)
      .then((machine) => setMachineName(machine.name || null))
      .catch(() => undefined);
    return () => controller.abort();
  }, [api, placementMachine]);

  const workspaceId = session?.workspace_id ?? null;
  const sendAccessAnswer: SendAccessAnswer = useCallback(
    async (requestId, decision, scope) => {
      if (!workspaceId) return 'failed';
      try {
        await api.answerAccess(workspaceId, requestId, { session_id: sessionId, decision, scope: scope ?? 'sandbox' });
        return 'sent';
      } catch (err) {
        if (isApiError(err, 'conflict')) {
          // Answered by someone else, or closed (the sandbox does not hold the connection any
          // more): its answer event says which, when the session gets one.
          toast({ tone: 'info', title: t('notOpen') });
          return 'not_open';
        }
        report(err, msg('agentSessions.view.answerNotSent'));
        return 'failed';
      }
    },
    [api, report, sessionId, t, workspaceId],
  );

  /** Sends a message; true or false is the whole answer, so that a card and the box can use it. */
  const send = useCallback(
    async (content: string | ContentBlock[]): Promise<SendResult> => {
      try {
        await api.prompt(sessionId, content);
        setFollowing(true);
        return { sent: true };
      } catch (err) {
        if (isApiError(err, 'invalid')) return { sent: false, refused: err.message };
        report(err, msg('agentSessions.view.messageNotSent'));
        return { sent: false };
      }
    },
    [api, report, sessionId],
  );
  const [goingOn, setGoingOn] = useState(false);
  const goOn = useCallback(async (content: string | ContentBlock[]) => {
    setGoingOn(true);
    const result = await send(content);
    if (!result.sent && result.refused) toast({ tone: 'error', title: t('messageNotSent'), detail: result.refused });
    setGoingOn(false);
  }, [send, t]);

  const stop = async () => {
    setStopping(true);
    try {
      await api.cancel(sessionId);
    } catch (err) {
      report(err, msg('agentSessions.view.turnNotStopped'));
    } finally {
      setStopping(false);
    }
  };

  const resume = async () => {
    try {
      await api.resume(sessionId);
    } catch (err) {
      report(err, msg('agentSessions.view.notResumed'));
    }
  };

  const close = async () => {
    setClosing(true);
    try {
      await api.close(sessionId);
      setConfirmClose(false);
      void refresh();
    } catch (err) {
      report(err, msg('agentSessions.view.notClosed'));
    } finally {
      setClosing(false);
    }
  };

  // -- terminal takeover -------------------------------------------------------------------
  const takeOver = async (cancelTurn: boolean) => {
    setTakingOver(true);
    try {
      await api.takeOver(sessionId, cancelTurn);
      setConfirmTakeOver(false);
      setTerminalEnd(null);
      void refresh();
    } catch (err) {
      if (!cancelTurn && isApiError(err, 'turn_running')) {
        // A turn started since: the person confirms its cancel.
        setConfirmTakeOver(true);
      } else {
        setConfirmTakeOver(false);
        report(err, msg('agentSessions.view.terminalNotStarted'));
      }
    } finally {
      setTakingOver(false);
    }
  };

  const startTakeOver = () => {
    if (state === 'running') setConfirmTakeOver(true);
    else void takeOver(false);
  };

  const giveBack = async () => {
    setGivingBack(true);
    try {
      await api.giveBack(sessionId);
      void refresh();
    } catch (err) {
      report(err, msg('agentSessions.view.terminalNotGivenBack'));
    } finally {
      setGivingBack(false);
    }
  };

  const stillTakenOver = useCallback(
    async () => (await api.get(sessionId)).state === 'taken_over',
    [api, sessionId],
  );
  const terminalEnded = useCallback(
    (reason: string) => {
      setTerminalEnd(reason);
      void refresh();
    },
    [refresh],
  );

  // The person's own turn in progress keeps "Stop" usable while the turn ends.
  useEffect(() => {
    if (state && !CAN_STOP.includes(state)) setStopping(false);
  }, [state]);

  // The next takeover opens on its terminal.
  useEffect(() => {
    if (state !== 'taken_over') setTerminalTab('terminal');
  }, [state]);

  const usageWaitUntil = session?.usage_wait_until ?? null;
  const startedFor = session?.started_for ?? null;
  const task = useSessionTask(workspaceId, startedFor?.task_id ?? null, state !== null && !['starting', 'running'].includes(state));
  const canGoOn = !viewOnly && (state === 'idle' || state === 'stopped') && !usageWaitUntil;
  const taskId = task?.id ?? null;
  const failureActions = useMemo<FailureActions | null>(
    () =>
      viewOnly
        ? null
        : {
            onSend: canGoOn ? (content) => void goOn(content) : null,
            sending: goingOn,
            newSessionHref,
            task: taskId !== null && workspaceId ? { id: taskId, href: workTaskPath(workspaceId, taskId) } : null,
          },
    [canGoOn, goOn, goingOn, newSessionHref, taskId, viewOnly, workspaceId],
  );

  // -- what cannot be shown --------------------------------------------------------------
  if (error?.kind === 'not_found') {
    return (
      <EmptyState
        className="agent-session-missing"
        title={t('notFound')}
        description={t('notFoundDetail')}
        action={
          listHref ? (
            <Link href={listHref} className="agent-session-link">
              {t('backToSessions')}
            </Link>
          ) : undefined
        }
      />
    );
  }
  if (error?.kind === 'forbidden') {
    return (
      <div className="agent-session-missing">
        <Notice tone="error">{t('forbidden')}</Notice>
      </div>
    );
  }
  if (error) {
    return (
      <div className="agent-session-missing">
        <Notice tone="error">{error.message}</Notice>
      </div>
    );
  }
  if (!session && !events)
    return <SessionLoading label={follow === 'reconnecting' ? t('tryingAgain') : t('loading')} />;

  const settings = view.settings ?? session?.settings ?? null;
  const profile = session ? profileName?.(session.profile_id) || session.profile_id : '';
  const title = session ? sessionTitle(session, profile) : (events?.title ?? '');
  // "One of your logins" is not true for another person.
  const runsOn = session && !((viewOnly || !mine) && onLogin) ? loginText(session.credential, logins) : null;
  const requests = openRequests(view);
  const composerOff = state !== null && COMPOSER_OFF.includes(state);
  const canStop = !viewOnly && state !== null && CAN_STOP.includes(state);
  const ended = state !== null && ENDED.includes(state);
  const takenOver = state === 'taken_over';
  // No message starts a session again that lost its conversation: its card says so.
  const failure = state === 'stopped' ? failuresOf(view).last : null;
  const over = failure !== null && wayOn(failure) === 'new';
  const canTakeOver =
    !viewOnly && !!session && hasTerminal?.(session.profile_id) === true && state !== null && CAN_TAKE_OVER.includes(state);

  // -- what happens, in the header ---------------------------------------------------------
  // The events say it once they are read up to the session's; until then, the session as stored.
  const caughtUp = !session || view.lastSeq >= session.last_seq;
  const happens = state && {
    state,
    open_requests: requests,
    last_stop_reason: caughtUp ? lastEnd(view) : session?.last_stop_reason,
    usage_wait_until: usageWaitUntil,
  };
  const happening = happens && happeningOf(happens);
  const since = takenOver && mine && session?.lease ? clock(session.lease.since) : null;
  const usageWait = happening === 'usageLimit' ? usageWaitText(usageWaitUntil) : null;
  const says = usageWait ?? (since ? tHeader('terminalSince', { since }) : happening && happensSentence(happening, mine || events !== undefined));
  const whose = events ? events.subtitle : startedFor ? tHeader('ofTask', { agent: startedFor.agent, id: String(startedFor.task_id) }) : mine && !viewOnly ? tHeader('own') : profile;
  const model = [modelWords(settings?.model ?? UNKNOWN), effortWords(settings?.effort ?? UNKNOWN)].join(' · ');
  // Beside the title there is no room to say two times that nothing is known.
  const modelShort = [settings?.model, settings?.effort].some((each) => each?.value || each?.asked) ? model : modelWords(UNKNOWN);
  const factsShown = wide && factsOpen;
  // A run with no sandbox, or one that was refused: said with no click, too.
  const warned = view.placement && (view.placement.direct || view.placement.directRefused.length > 0);
  const placement = view.placement && (
    <span data-testid="agent-session-placement" data-direct={view.placement.direct ? '' : undefined} data-refused={view.placement.directRefused.length ? '' : undefined} title={t('machine', { id: view.placement.machineId })}>
      {placementText(view.placement, machineName)}
    </span>
  );

  const menu: MenuEntry[] = [
    ...(phone && canTakeOver ? [{ id: 'take-over', label: t('takeOver'), disabled: takingOver, onSelect: startTakeOver, testId: 'agent-session-take-over' }] : []),
    { id: 'resume', label: t('resume'), disabled: state !== 'stopped', onSelect: () => void resume() },
    { kind: 'separator', id: 'sep' },
    { id: 'close', label: t('closeSession'), destructive: true, disabled: state === 'closed', onSelect: () => setConfirmClose(true) },
  ];
  // One Stop: at the top on a computer, in the place of Send on a phone.
  const stopButton = canStop && (
    <Button size="sm" variant="secondary" onClick={() => void stop()} disabled={stopping} data-testid="agent-session-stop">
      {stopping ? <Spinner size={12} /> : <Square size={12} aria-hidden="true" />}
      {t('stop')}
    </Button>
  );
  const facts = (
    <SessionFacts
      workspaceId={workspaceId}
      task={task}
      view={view}
      atWork={state === 'running'}
      settings={settings}
      profile={profile && profile !== settings?.program ? profile : null}
      runsOn={runsOn}
      placement={placement}
      repository={session?.repository ?? null}
      stored={session?.usage}
      branch={
        // Its links are pages of Code.
        session?.repository && codeOffered ? (
          <SessionBranch session={session} state={state} api={api} title={pullTitle(session.title, view.turns, session.branch ?? '')} readOnly={viewOnly} />
        ) : null
      }
    />
  );
  const conversation = (
    <div className="agent-session-middle">
      <div className="agent-session-scroll" ref={openAtEnd} onScroll={onScroll} data-testid="agent-session-timeline">
        <div className="agent-session-timeline">
          {/* With events that are not read yet, the page does not know which start it is. */}
          {view.turns.length === 0 && state === 'starting' && (view.starting !== null || session?.last_seq === 0) && (
            <SessionStarting
              key={view.starting?.at}
              since={view.starting?.at ?? session?.created_at ?? null}
              first={view.starting?.first ?? true}
              repository={Boolean(session?.repository)}
              direct={session?.direct}
            />
          )}
          <SessionTimeline
            view={view}
            readOnly={viewOnly}
            currentUserId={currentUserId}
            onAnswer={sendAnswer}
            accessRights={viewOnly ? null : accessRights}
            onAccessAnswer={viewOnly ? undefined : sendAccessAnswer}
            brief={events !== undefined || startedFor !== null}
            failureActions={failureActions}
          />
        </div>
      </div>
      {newBelow && (
        <div className="agent-session-new-events">
          <Button size="sm" variant="secondary" onClick={toBottom}>
            {t('newEvents')} <ArrowDown size={12} aria-hidden="true" />
          </Button>
        </div>
      )}
    </div>
  );
  const waitsFor = requests.find((request) => request.kind !== 'access')?.kind;
  const placeholder =
    state === 'waiting'
      ? t(waitsFor === 'question' ? 'answerQuestionFirst' : 'answerFirst')
      : state === 'starting'
        ? t('startsNow')
        : composerOff
          ? t('working')
          : t('writeToAgent');

  return (
    <div
      ref={root}
      className="agent-session-view"
      data-state={state ?? undefined}
      data-read-only={viewOnly ? '' : undefined}
      data-narrow={wide ? undefined : ''}
    >
      <div className="agent-session-main">
        <header className="agent-session-header">
          <div className="agent-session-header-text">
            {!(phone && titleInShell) && (
              <h1 className="agent-session-title own-direction" dir="auto" title={title}>
                {title}
              </h1>
            )}
            <p className="agent-session-now-line" data-testid="agent-session-state" data-happens={happening ?? undefined}>
              {happening && <StateSign state={signOf(happening)} hidden={!phone && !events} label={says ?? undefined} />}
              <span>
                {/* On a phone the button that gives back takes the place. */}
                {!(phone && takenOver) && whose}
                {!phone && !events && says && <>. <span data-testid={usageWait ? 'agent-session-usage-wait' : undefined}>{says}</span></>}
                {wide && !factsOpen && <> {[settings?.program, model].filter(Boolean).join(' · ')}</>}
              </span>
            </p>
            {warned && !factsShown && <p className="agent-session-note">{placementText(view.placement!, machineName)}</p>}
            {follow === 'reconnecting' && (
              <p className="agent-session-note" role="status" title={t('reconnectingHint')}>
                {t('reconnecting')}
              </p>
            )}
          </div>
          <div className="agent-session-header-actions">
            {!wide && (
              <button type="button" className="agent-session-model touch-target" aria-haspopup="dialog" onClick={() => setFactsDialog(true)} data-testid="agent-session-facts-open">
                <span className="sr-only">{tFacts('open')}: </span>
                <span className="agent-session-model-words" dir="auto">{modelShort}</span>
                <ChevronDown size={14} aria-hidden="true" />
              </button>
            )}
            {!phone && canTakeOver && (
              <Button size="sm" variant="ghost" onClick={startTakeOver} disabled={takingOver} title={t('takeOverHint')} data-testid="agent-session-take-over">
                {takingOver ? <Spinner size={12} /> : <SquareTerminal size={14} aria-hidden="true" />}
                {t('takeOver')}
              </Button>
            )}
            {!viewOnly && takenOver && (
              <Button size="sm" onClick={() => void giveBack()} disabled={givingBack} title={t('giveBackHint')} data-testid="agent-session-give-back">
                {givingBack ? <Spinner size={12} /> : <Undo2 size={14} aria-hidden="true" />}
                {phone ? t('giveBack') : t('giveBackToAgent')}
              </Button>
            )}
            {!phone && stopButton}
            {wide && (
              <Button
                size="icon"
                variant="ghost"
                aria-label={tFacts('title')}
                title={tFacts('title')}
                aria-expanded={factsOpen}
                onClick={() => setFactsOpen(!factsOpen)}
                data-testid="agent-session-facts-toggle"
              >
                <PanelRight size={16} aria-hidden="true" className="rtl:-scale-x-100" />
              </Button>
            )}
            {!viewOnly && (
              <Menu
                align="end"
                items={menu}
                testId="agent-session-menu"
                trigger={
                  <Button size="icon" variant="ghost" aria-label={tCommon('moreActions')}>
                    <MoreHorizontal size={16} aria-hidden="true" />
                  </Button>
                }
              />
            )}
          </div>
        </header>

        {!viewOnly && !takenOver && terminalEnd !== null && (
          <div className="agent-session-terminal-end" data-testid="agent-session-terminal-end">
            <Notice tone="info">{terminalEndLabel(terminalEnd)}</Notice>
          </div>
        )}
        {!viewOnly && takenOver && session ? (
          <>
            <Tabs
              className="agent-session-tabs"
              label={tHeader('views')}
              value={terminalTab}
              onChange={setTerminalTab}
              items={[
                { id: 'terminal', label: tHeader('terminal') },
                { id: 'conversation', label: tHeader('conversation') },
              ]}
            />
            {/* It stays while the conversation shows: its connection holds the keyboard. */}
            <div className="agent-session-terminal-place" hidden={terminalTab !== 'terminal'}>
              <TerminalPanel key={session.id} sessionId={session.id} stillTakenOver={stillTakenOver} onEnded={terminalEnded} />
            </div>
            {terminalTab === 'conversation' && (
              <>
                {conversation}
                <p className="agent-session-end-note" data-testid="agent-session-taken-over-note">
                  {t('terminalNote')}
                </p>
              </>
            )}
          </>
        ) : (
          conversation
        )}

        {/* It stays while the terminal shows: it holds the message that is not sent yet, and its files. */}
        {!viewOnly && (
          <footer className="agent-session-footer" hidden={takenOver}>
            {ended ? (
              <p className="agent-session-end-note">{state === 'failed' ? t('failedNote') : t('closedNote')}</p>
            ) : (
              <>
                {state === 'stopped' && !over && (
                  <p className="agent-session-note" data-testid="agent-session-stopped-note">
                    {phone && usageWait ? `${usageWait} ` : ''}
                    {stoppedNote(view, usageWaitUntil)}
                  </p>
                )}
                <SessionComposer sessionId={sessionId} api={api} off={composerOff} placeholder={placeholder} stop={phone && stopButton ? stopButton : undefined} onSend={send} />
              </>
            )}
          </footer>
        )}
      </div>

      {factsShown && (
        <SideSheet label={tFacts('title')} className="agent-session-facts-column w-[304px]">
          {facts}
        </SideSheet>
      )}
      <Dialog open={factsDialog && !wide} title={tFacts('title')} onClose={() => setFactsDialog(false)}>
        {facts}
      </Dialog>

      <ConfirmDialog
        open={confirmTakeOver}
        title={t('confirmTakeOver.title')}
        description={t('confirmTakeOver.detail')}
        confirmLabel={t('confirmTakeOver.confirm')}
        cancelLabel={t('confirmTakeOver.keep')}
        busy={takingOver}
        onConfirm={() => void takeOver(true)}
        onCancel={() => setConfirmTakeOver(false)}
      />
      <ConfirmDialog
        open={confirmClose}
        title={t('confirmClose.title')}
        description={t('confirmClose.detail')}
        confirmLabel={tCommon('close')}
        busy={closing}
        onConfirm={() => void close()}
        onCancel={() => setConfirmClose(false)}
      />
    </div>
  );
}
