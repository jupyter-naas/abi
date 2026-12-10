'use client';

/**
 * One agent session: a header (title, profile, state, usage, Stop, ⋯), the timeline of its
 * turns, live, and a composer. `readOnly` shows the same session with no write control (no
 * composer, no buttons on the cards, no Stop, no menu): a page that shows another person's
 * run uses it.
 *
 * `events` follows another stream of the session's events (a work run's), with no read of the
 * session: the view is then read only, with the source's title.
 *
 * The composer takes files too: pasted, dropped or picked. Each one uploads at once into the
 * session's sandbox and shows as a chip; Send gives the text and the links of the ready files
 * (off while a file uploads).
 *
 * Terminal takeover: when the session's profile has a TUI, "Take over" runs it in place of the
 * agent (during a turn after a confirm: the turn is cancelled). While the session is
 * `taken_over` the terminal panel shows and the composer is off; "Give back" starts the agent
 * again, and the TUI's turns come in the timeline marked "From the terminal".
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from 'react';
import Link from 'next/link';
import { ArrowDown, MoreHorizontal, Paperclip, Send, Square, SquareTerminal, Undo2 } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { Field } from '@/components/ui/field';
import { Textarea } from '@/components/ui/input';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { Notice } from '@/components/ui/notice';
import { Loading, Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { useAuthStore } from '@/stores/auth';
import { cn } from '@/lib/utils';
import { isApiError, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import {
  admit,
  attachmentsReducer,
  canSend,
  filesOfPaste,
  formatBytes,
  MAX_FILE_BYTES,
  MAX_PROMPT_FILES,
  newAttachment,
  promptContent,
  readyIds,
  type Attachment,
  type AttachmentAction,
} from '@/lib/agent-sessions/attachments';
import { openRequests } from '@/lib/agent-sessions/reducer';
import { placementText } from '@/lib/agent-sessions/run-on';
import { runsOnText, usageWaitText } from '@/lib/agent-sessions/credential';
import { stoppedNote } from '@/lib/agent-sessions/stop-note';
import { listLogins, ORGANISATION, type LoginList } from '@/lib/agent-logins';
import { useLoginsOffered } from '@/hooks/use-logins-offered';
import { stateLabel, stateTone } from '@/lib/agent-sessions/list-model';
import { compactCount as compact, formatCost } from '@/lib/agent-sessions/usage-format';
import { terminalEndLabel } from '@/lib/agent-sessions/terminal-socket';
import type { AgentSession, AnswerInput, SessionState } from '@/lib/agent-sessions/types';
import type { SessionAccessRights } from '@/lib/agent-sessions/sandbox-policy';
import type { SendAccessAnswer } from './request-cards';
import { FileChip } from './file-chip';
import { useAgentSession, type SessionEventSource } from './use-agent-session';
import { SessionTimeline } from './session-timeline';
import { TerminalPanel } from './terminal-panel';
import './agent-session.css';

/** How near the bottom (px) still counts as "at the bottom": the timeline follows. */
const FOLLOW_SLACK_PX = 48;

const COMPOSER_OFF: readonly SessionState[] = ['starting', 'running', 'waiting', 'taken_over'];
const CAN_STOP: readonly SessionState[] = ['running', 'waiting'];
/** The states a takeover starts from (`running` with a confirm: the turn is cancelled). */
const CAN_TAKE_OVER: readonly SessionState[] = ['idle', 'stopped', 'waiting', 'running'];
const ENDED: readonly SessionState[] = ['closed', 'failed'];

function UsageMeter({ used, size, cost }: { used: number; size: number; cost: { amount: number; currency: string } | null }) {
  const ratio = size > 0 ? Math.min(1, used / size) : 0;
  const percent = Math.round(ratio * 100);
  const costText = cost ? formatCost(cost.amount, cost.currency) : null;
  return (
    <span className="agent-session-usage" title={`Context: ${used.toLocaleString('en-US')} of ${size.toLocaleString('en-US')} tokens (${percent}%)`}>
      <span
        className="agent-session-usage-bar"
        role="meter"
        aria-label="Context used"
        aria-valuemin={0}
        aria-valuemax={size}
        aria-valuenow={used}
      >
        <span className={`agent-session-usage-fill${ratio > 0.9 ? ' is-high' : ''}`} style={{ width: `${percent}%` }} />
      </span>
      <span className="agent-session-usage-text">
        {compact(used)} / {compact(size)}
      </span>
      {costText && <span className="agent-session-usage-cost">{costText}</span>}
    </span>
  );
}

export function AgentSessionView({
  sessionId,
  api,
  readOnly = false,
  profileName,
  hasTerminal,
  listHref,
  onSessionChange,
  events,
}: {
  sessionId: string;
  api: AgentSessionsApi;
  /** No write control: no composer, no buttons on the cards, no Stop, no menu. */
  readOnly?: boolean;
  /** The name of the session's profile, when the caller knows it. */
  profileName?: (profileId: string) => string | undefined;
  /** Whether the profile's program has a TUI (a session of it can be taken over). */
  hasTerminal?: (profileId: string) => boolean | undefined;
  /** Where "not found" leads back to. */
  listHref?: string;
  /** The session as read, after each change of its state. */
  onSessionChange?: (session: AgentSession) => void;
  /** Another stream of its events (a work run's): read only, and the session is not read. */
  events?: SessionEventSource;
}) {
  const { session, view, error, follow, refresh } = useAgentSession(sessionId, api, onSessionChange, events);
  const viewOnly = readOnly || events !== undefined;
  const currentUserId = useAuthStore((s) => s.user?.id ?? null);
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [promptError, setPromptError] = useState<string | null>(null);
  const [files, dispatchToFiles] = useReducer(attachmentsReducer, []);
  // The chips as they are after every action, also those not rendered yet: two
  // adds before a render (a paste, then a drop) both count the first one.
  const filesNow = useRef<Attachment[]>([]);
  const dispatchFiles = useCallback((action: AttachmentAction) => {
    filesNow.current = attachmentsReducer(filesNow.current, action);
    dispatchToFiles(action);
  }, []);
  // No file while a message is sent or the composer is off (set after each render,
  // and at once when a send starts).
  const filesBlocked = useRef(false);
  const [dragging, setDragging] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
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

  const toBottom = () => {
    const node = scroller.current;
    if (node) node.scrollTop = node.scrollHeight;
    setFollowing(true);
    setNewBelow(false);
  };

  // -- actions ------------------------------------------------------------------------
  const report = useCallback(
    (err: unknown, fallback: string) => {
      if (isApiError(err, 'turn_running')) {
        toast({ tone: 'error', title: 'A turn runs already', detail: 'Wait for it to end, or stop it.' });
        void refresh();
      } else if (isApiError(err, 'capacity')) {
        toast({ tone: 'error', title: 'No free agent slot. Try again later.' });
      } else if (isApiError(err)) {
        toast({ tone: 'error', title: fallback, detail: err.message });
      } else {
        toast({ tone: 'error', title: fallback });
      }
    },
    [refresh],
  );

  const sendAnswer = useCallback(
    async (requestId: string, answer: AnswerInput): Promise<boolean> => {
      try {
        await api.answer(sessionId, requestId, answer);
        return true;
      } catch (err) {
        if (isApiError(err, 'request_not_open')) {
          // Answered or closed already: its answer event shows soon.
          toast({ tone: 'info', title: 'This request is answered already' });
          return true;
        }
        report(err, 'The answer was not sent');
        return false;
      }
    },
    [api, report, sessionId],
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
          toast({ tone: 'info', title: 'This request is not open any more' });
          return 'not_open';
        }
        report(err, 'The answer was not sent');
        return 'failed';
      }
    },
    [api, report, sessionId, workspaceId],
  );

  // -- files: each one uploads at once and shows as a chip ----------------------------------
  const addFiles = useCallback(
    (list: File[]) => {
      if (list.length === 0) return;
      if (filesBlocked.current) {
        toast({ tone: 'error', title: 'Add files when the agent waits for your message' });
        return;
      }
      const { accepted, tooBig, tooMany } = admit(list, filesNow.current);
      if (tooBig.length > 0) {
        toast({
          tone: 'error',
          title: tooBig.length === 1 ? 'This file is too big' : 'These files are too big',
          detail: `A file has at most ${formatBytes(MAX_FILE_BYTES)}: ${tooBig.join(', ')}`,
        });
      }
      if (tooMany.length > 0) {
        toast({ tone: 'error', title: `A message has at most ${MAX_PROMPT_FILES} files`, detail: tooMany.join(', ') });
      }
      const added = accepted.map((file) => ({ file, attachment: newAttachment(file) }));
      if (added.length === 0) return;
      dispatchFiles({ type: 'add', attachments: added.map((a) => a.attachment) });
      for (const { file, attachment } of added) {
        api.addFile(sessionId, file).then(
          (link) => dispatchFiles({ type: 'ready', id: attachment.id, link }),
          (err: unknown) =>
            dispatchFiles({
              type: 'failed',
              id: attachment.id,
              error: isApiError(err) ? err.message : 'The file was not added',
            }),
        );
      }
    },
    [api, dispatchFiles, sessionId],
  );

  const sendPrompt = async () => {
    const current = filesNow.current;
    if (sending || !canSend(text, current)) return;
    const content = promptContent(text, current);
    const sent = readyIds(current);
    filesBlocked.current = true;
    setSending(true);
    setPromptError(null);
    try {
      await api.prompt(sessionId, content);
      setText('');
      dispatchFiles({ type: 'sent', ids: sent });
      setFollowing(true);
    } catch (err) {
      if (isApiError(err, 'invalid')) setPromptError(err.message);
      else report(err, 'The message was not sent');
    } finally {
      setSending(false);
    }
  };

  const stop = async () => {
    setStopping(true);
    try {
      await api.cancel(sessionId);
    } catch (err) {
      report(err, 'The turn was not stopped');
    } finally {
      setStopping(false);
    }
  };

  const resume = async () => {
    try {
      await api.resume(sessionId);
    } catch (err) {
      report(err, 'The session did not resume');
    }
  };

  const close = async () => {
    setClosing(true);
    try {
      await api.close(sessionId);
      setConfirmClose(false);
      void refresh();
    } catch (err) {
      report(err, 'The session was not closed');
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
        report(err, 'The terminal did not start');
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
      report(err, 'The terminal was not given back');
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

  // No file while the agent works or a message is sent (a send sets it at once too).
  const filesOff = state !== null && COMPOSER_OFF.includes(state);
  useEffect(() => {
    filesBlocked.current = filesOff || sending;
  }, [filesOff, sending]);

  const menu = useMemo<MenuEntry[]>(
    () => [
      { id: 'resume', label: 'Resume', disabled: state !== 'stopped', onSelect: () => void resume() },
      { kind: 'separator', id: 'sep' },
      { id: 'close', label: 'Close the session', destructive: true, disabled: state === 'closed', keepOpen: false, onSelect: () => setConfirmClose(true) },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [state],
  );

  // -- what cannot be shown --------------------------------------------------------------
  if (error?.kind === 'not_found') {
    return (
      <EmptyState
        className="agent-session-missing"
        title="This session was not found"
        description="It does not exist, or it is not yours."
        action={
          listHref ? (
            <Link href={listHref} className="agent-session-link">
              Back to the sessions
            </Link>
          ) : undefined
        }
      />
    );
  }
  if (error?.kind === 'forbidden') {
    return (
      <div className="agent-session-missing">
        <Notice tone="error">You may not open this session.</Notice>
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
    return <Loading label={follow === 'reconnecting' ? 'The session could not be read. Trying again…' : 'Loading the session…'} />;

  const profile = session ? profileName?.(session.profile_id) || session.profile_id : '';
  const title = session ? session.title || profile : (events?.title ?? '');
  const subtitle = session
    ? `${profile}${session.repository ? ` · ${session.repository}${session.branch ? `@${session.branch}` : ''}` : ''}`
    : (events?.subtitle ?? '');
  const runsOn = session ? runsOnText(session.credential, logins) : null;
  const usageWait = session && state === 'stopped' ? usageWaitText(session.usage_wait_until) : null;
  // The agent waits for these. An access request is the sandbox's: it does not stop a turn, and
  // a workspace admin often answers it, so it is not counted here.
  const open = openRequests(view).filter((request) => request.kind !== 'access');
  const composerOff = filesOff;
  const canStop = !viewOnly && state !== null && CAN_STOP.includes(state);
  const ended = state !== null && ENDED.includes(state);
  const takenOver = state === 'taken_over';
  const canTakeOver =
    !viewOnly && !!session && hasTerminal?.(session.profile_id) === true && state !== null && CAN_TAKE_OVER.includes(state);

  return (
    <div className="agent-session-view" data-state={state ?? undefined} data-read-only={viewOnly ? '' : undefined}>
      <header className="agent-session-header">
        <div className="agent-session-header-text">
          <h1 className="agent-session-title">{title}</h1>
          {subtitle && <p className="agent-session-subtitle">{subtitle}</p>}
          {runsOn && (
            <p className="agent-session-credential" data-testid="agent-session-credential">
              {runsOn}
            </p>
          )}
          {usageWait && (
            <p
              className="agent-session-usage-wait text-amber-700 dark:text-amber-400"
              data-testid="agent-session-usage-wait"
            >
              {usageWait}
            </p>
          )}
          {view.placement && (
            <p
              className={cn(
                'agent-session-placement',
                (view.placement.direct || view.placement.directRefused.length > 0) && 'text-amber-700 dark:text-amber-400',
              )}
              data-testid="agent-session-placement"
              data-direct={view.placement.direct ? '' : undefined}
              data-refused={view.placement.directRefused.length ? '' : undefined}
              title={`Machine ${view.placement.machineId}`}
            >
              {placementText(view.placement, machineName)}
            </p>
          )}
        </div>
        <div className="agent-session-header-actions">
          {view.usage.context && <UsageMeter used={view.usage.context.used} size={view.usage.context.size} cost={view.usage.cost} />}
          {state && (
            <Badge variant={stateTone(state)} data-testid="agent-session-state">
              {state === 'starting' && <Spinner size={10} />}
              {stateLabel(state)}
            </Badge>
          )}
          {follow === 'reconnecting' && (
            <Badge variant="warning" title="The connection dropped: it connects again">
              Reconnecting…
            </Badge>
          )}
          {canTakeOver && (
            <Button
              size="sm"
              variant="secondary"
              onClick={startTakeOver}
              disabled={takingOver}
              title="Work in the agent's own terminal, in the same session"
              data-testid="agent-session-take-over"
            >
              {takingOver ? <Spinner size={12} /> : <SquareTerminal size={12} aria-hidden="true" />}
              Take over
            </Button>
          )}
          {!viewOnly && takenOver && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void giveBack()}
              disabled={givingBack}
              title="Stop the terminal and give the session back to the agent"
              data-testid="agent-session-give-back"
            >
              {givingBack ? <Spinner size={12} /> : <Undo2 size={12} aria-hidden="true" />}
              Give back
            </Button>
          )}
          {canStop && (
            <Button size="sm" variant="secondary" onClick={() => void stop()} disabled={stopping} data-testid="agent-session-stop">
              {stopping ? <Spinner size={12} /> : <Square size={12} aria-hidden="true" />}
              Stop
            </Button>
          )}
          {!viewOnly && (
            <Menu
              align="end"
              items={menu}
              testId="agent-session-menu"
              trigger={
                <Button size="icon" variant="ghost" aria-label="More actions">
                  <MoreHorizontal size={16} aria-hidden="true" />
                </Button>
              }
            />
          )}
        </div>
      </header>

      {!viewOnly && takenOver && session && (
        <TerminalPanel
          key={session.id}
          sessionId={session.id}
          lease={session.lease ?? null}
          stillTakenOver={stillTakenOver}
          onEnded={terminalEnded}
        />
      )}
      {!viewOnly && !takenOver && terminalEnd !== null && (
        <div className="agent-session-terminal-end" data-testid="agent-session-terminal-end">
          <Notice tone="info">{terminalEndLabel(terminalEnd)}</Notice>
        </div>
      )}

      <div className="agent-session-scroll" ref={scroller} onScroll={onScroll} data-testid="agent-session-timeline">
        <div className="agent-session-timeline">
          {view.turns.length === 0 && state === 'starting' && (
            <p className="agent-session-status-line">The agent starts…</p>
          )}
          <SessionTimeline
            view={view}
            readOnly={viewOnly}
            currentUserId={currentUserId}
            onAnswer={sendAnswer}
            accessRights={viewOnly ? null : accessRights}
            onAccessAnswer={viewOnly ? undefined : sendAccessAnswer}
          />
        </div>
      </div>
      {newBelow && (
        <div className="agent-session-new-events">
          <Button size="sm" variant="secondary" onClick={toBottom}>
            New events <ArrowDown size={12} aria-hidden="true" />
          </Button>
        </div>
      )}

      {!viewOnly && (
        <footer className="agent-session-footer">
          {ended ? (
            <Notice tone={state === 'failed' ? 'error' : 'info'}>
              {state === 'failed'
                ? 'The session failed to start. It is read only: start a new session.'
                : 'The session is closed. It is read only: start a new session.'}
            </Notice>
          ) : (
            <>
              {state === 'stopped' && (
                <p className="agent-session-note" data-testid="agent-session-stopped-note">
                  {stoppedNote(view, session?.usage_wait_until)}
                </p>
              )}
              {takenOver && (
                <p className="agent-session-note" data-testid="agent-session-taken-over-note">
                  You work in the terminal above. Give it back to write to the agent here.
                </p>
              )}
              {open.length > 0 && (
                <p className="agent-session-note">
                  The agent waits for your answer above ({open.length} {open.length === 1 ? 'request' : 'requests'}).
                </p>
              )}
              <form
                className="agent-session-composer"
                data-dragging={dragging ? '' : undefined}
                onSubmit={(e) => {
                  e.preventDefault();
                  void sendPrompt();
                }}
                onDragOver={(e) => {
                  if (!Array.from(e.dataTransfer.types).includes('Files')) return;
                  e.preventDefault();
                  e.dataTransfer.dropEffect = 'copy';
                  setDragging(true);
                }}
                onDragLeave={(e) => {
                  if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
                }}
                onDrop={(e) => {
                  setDragging(false);
                  if (e.dataTransfer.files.length === 0) return;
                  e.preventDefault();
                  addFiles(Array.from(e.dataTransfer.files));
                }}
              >
                {files.length > 0 && (
                  <div className="agent-session-files agent-session-composer-files" aria-label="Files to send" data-testid="agent-session-composer-files">
                    {files.map((file) => (
                      <FileChip
                        key={file.id}
                        name={file.name}
                        size={file.size}
                        mimeType={file.mimeType}
                        status={file.status}
                        error={file.error}
                        onRemove={() => dispatchFiles({ type: 'remove', id: file.id })}
                      />
                    ))}
                  </div>
                )}
                <Field label={<span className="sr-only">Message</span>} error={promptError ?? undefined} className="agent-session-composer-field">
                  <Textarea
                    aria-label="Message to the agent"
                    placeholder={
                      takenOver
                        ? 'The session is in the terminal'
                        : composerOff
                          ? 'The agent is working…'
                          : 'Write to the agent (Ctrl+Enter sends)'
                    }
                    value={text}
                    rows={3}
                    disabled={composerOff || sending}
                    onChange={(e) => setText(e.target.value)}
                    onPaste={(e) => {
                      // A pasted file becomes a chip; pasted text stays text.
                      const pasted = filesOfPaste(e.clipboardData);
                      if (pasted.length === 0) return;
                      e.preventDefault();
                      addFiles(pasted);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                        e.preventDefault();
                        void sendPrompt();
                      }
                    }}
                    data-testid="agent-session-composer"
                  />
                </Field>
                <div className="agent-session-composer-actions">
                  <input
                    ref={picker}
                    type="file"
                    multiple
                    hidden
                    data-testid="agent-session-file-input"
                    onChange={(e) => {
                      addFiles(Array.from(e.target.files ?? []));
                      e.target.value = '';
                    }}
                  />
                  <Button
                    size="icon"
                    variant="ghost"
                    aria-label="Add files"
                    title="Add files (or paste, or drop them here)"
                    disabled={composerOff || sending}
                    onClick={() => picker.current?.click()}
                    data-testid="agent-session-attach"
                  >
                    <Paperclip size={16} aria-hidden="true" />
                  </Button>
                  {canStop ? (
                    <Button variant="secondary" onClick={() => void stop()} disabled={stopping}>
                      {stopping ? <Spinner size={14} /> : <Square size={14} aria-hidden="true" />}
                      Stop
                    </Button>
                  ) : (
                    <Button type="submit" disabled={composerOff || sending || !canSend(text, files)} data-testid="agent-session-send">
                      {sending ? <Spinner size={14} /> : <Send size={14} aria-hidden="true" />}
                      Send
                    </Button>
                  )}
                </div>
              </form>
            </>
          )}
        </footer>
      )}

      <ConfirmDialog
        open={confirmTakeOver}
        title="Take over during a turn?"
        description="The running turn is cancelled. Then the agent's own terminal starts in the same session."
        confirmLabel="Cancel the turn and take over"
        cancelLabel="Keep the turn"
        busy={takingOver}
        onConfirm={() => void takeOver(true)}
        onCancel={() => setConfirmTakeOver(false)}
      />
      <ConfirmDialog
        open={confirmClose}
        title="Close this session?"
        description="The agent stops and the session becomes read only. You cannot open it again."
        confirmLabel="Close"
        busy={closing}
        onConfirm={() => void close()}
        onCancel={() => setConfirmClose(false)}
      />
    </div>
  );
}
