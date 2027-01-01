'use client';

/**
 * One coordinator's chat, beside the list of them: what its agent works with (a click changes it), its
 * threads as tabs, the text, its open requests and the message box. A message wakes the coordinator, or
 * the thread's agent.
 *
 * To open a thread marks it as read, so the arrow keys only move between the tabs and Enter opens. An
 * ended thread is in a menu at the end, to read. While the coordinator is off, its chat can be read.
 * A coordinator is personal: only its person reads it and writes to it.
 */
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { AlarmClock, ArrowLeft, ArrowUp, Bot, ChevronDown, MoreHorizontal, Plus, SlidersHorizontal, SquareTerminal, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { Textarea } from '@/components/ui/input';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { LoadError, Notice } from '@/components/ui/notice';
import { RequestCard } from '@/components/ui/request-card';
import { SideSheet } from '@/components/ui/side-sheet';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { Spinner } from '@/components/ui/spinner';
import { StateSign } from '@/components/ui/state-sign';
import { Tabs } from '@/components/ui/tabs';
import { toast } from '@/components/ui/toast';
import { useReadSessions } from '@/components/agent-session/use-read-sessions';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSession } from '@/lib/agent-sessions/types';
import { errorMessage } from '@/lib/work/api';
import {
  MAX_MESSAGE,
  coordinatorTitle,
  firstUnread,
  newestEntry,
  threadEnded,
  type Coordinator,
  type CoordinatorRequest,
  type CoordinatorsApi,
  type CoordinatorThread,
} from '@/lib/work/coordinators';
import { coordinatorNow, logBlocks, requestsIn, requestsOf, requestTitle } from '@/lib/work/coordinator-words';
import type { RecipeOption } from '@/lib/work/types';
import { AgentRecipe } from './agent-recipe';
import { CoordinatorLog } from './coordinator-log';
import { NewThreadDialog } from './new-thread-dialog';
import { ProfileDialog } from './profile-dialog';
import { RequestDetail, useRequestAnswers } from './request-actions';
import { RequestFrom } from './request-list';
import { useCoordinatorChat } from './use-coordinator-chat';
import type { CoordinatorSwitch } from './use-coordinator-switch';

/** The requests above the message box; the others are in Requests. */
const CARDS = 2;
const MAIN = 'main';
/** Nearer to the end than this, the text follows what comes. */
const NEAR_END = 80;

export interface CoordinatorChatProps {
  workspaceId: string;
  api: CoordinatorsApi;
  sessionsApi: AgentSessionsApi;
  coordinator: Coordinator;
  /** Every request of the panel. */
  requests: readonly CoordinatorRequest[];
  /** The coordinators' sessions, read as the person. */
  sessions: ReadonlyMap<string, AgentSession | null>;
  profiles: readonly RecipeOption[];
  /** The profile each agent provider names (`workflow-options`). */
  providers?: Readonly<Record<string, string>>;
  projectNames: ReadonlyMap<number, string>;
  /** The thread open, or null for the main chat. */
  threadId: number | null;
  /** Goes up at each change of a chat: the log and the threads are read again. */
  turn: number;
  /** A phone: the chat has the whole screen, and a way back to the list. */
  phone?: boolean;
  requestsHref: string;
  power: CoordinatorSwitch;
  onBack: () => void;
  onThread: (threadId: number | null) => void;
  onChanged: (coordinator: Coordinator) => void;
  onSettled: () => void;
}

export function CoordinatorChat({
  workspaceId,
  api,
  sessionsApi,
  coordinator,
  requests,
  sessions,
  profiles,
  providers,
  projectNames,
  threadId,
  turn,
  phone = false,
  requestsHref,
  power,
  onBack,
  onThread,
  onChanged,
  onSettled,
}: CoordinatorChatProps) {
  const t = useTranslations('work.coordinators.chat');
  const tList = useTranslations('work.coordinators.list');
  const router = useRouter();
  const key = coordinator.key;
  const title = coordinatorTitle(coordinator, projectNames);
  const [threads, setThreads] = useState<CoordinatorThread[] | null>(null);
  const [threadsError, setThreadsError] = useState<string | null>(null);
  const [threadReads, setThreadReads] = useState(0);
  const [opening, setOpening] = useState(false);
  const [closing, setClosing] = useState<CoordinatorThread | null>(null);
  const [agentOpen, setAgentOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const chat = useCoordinatorChat(api, workspaceId, key, threadId, turn);
  const answers = useRequestAnswers(api, workspaceId, onSettled);
  const tabs = useRef<HTMLDivElement>(null);
  const sheet = useRef<HTMLElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    api.threads(workspaceId, key, controller.signal).then(
      (list) => {
        if (controller.signal.aborted) return;
        setThreads(list.items);
        setThreadsError(null);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setThreadsError(errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, key, turn, threadReads]);

  const thread = threadId === null ? null : (threads ?? []).find((each) => each.id === threadId) ?? null;
  const ended = thread !== null && threadEnded(thread);
  const openThreads = (threads ?? []).filter((each) => !threadEnded(each));
  const endedThreads = (threads ?? []).filter(threadEnded);

  // The session of this chat: the coordinator's, or the thread's agent's.
  const sessionId = thread ? thread.session_id : coordinator.session_id;
  const threadSession = thread?.session_id ? [thread.session_id] : [];
  const threadSessions = useReadSessions(sessionsApi, threadSession, thread?.live ? threadSession : []);
  const read = thread ? threadSessions : sessions;

  const asked = useMemo(() => {
    const own = requestsOf(coordinator, requests);
    if (threadId === null) return own;
    const here = requestsIn(chat.entries ?? []);
    return own.filter((request) => here.has(request.id));
  }, [coordinator, requests, threadId, chat.entries]);
  const now = coordinatorNow(thread ? { ...thread, enabled: coordinator.enabled } : coordinator, {
    asks: asked.some((request) => request.may_approve),
    session: sessionId ? read.get(sessionId) : null,
  });

  const unreadAt = useMemo(
    () => (chat.entries && chat.markAt !== null ? firstUnread(chat.entries, chat.markAt) : null),
    [chat.entries, chat.markAt],
  );
  const blocks = useMemo(
    () => logBlocks(chat.entries ?? [], unreadAt, new Set(asked.map((request) => request.id))),
    [chat.entries, unreadAt, asked],
  );

  // The tab of the open thread is in sight, also when the line of them scrolls.
  const tabCount = openThreads.length;
  useEffect(() => {
    tabs.current?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  }, [threadId, tabCount]);

  // On a phone the chat covers the list: the focus comes with it.
  useEffect(() => {
    if (phone) sheet.current?.focus({ preventScroll: true });
  }, [phone]);

  const wake = async () => {
    setBusy(true);
    try {
      onChanged(await api.wake(workspaceId, key));
      toast.success(t('woken'), title);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };
  const closeThread = async (target: CoordinatorThread) => {
    setBusy(true);
    try {
      const closed = await api.closeThread(workspaceId, key, target.id);
      setThreads((list) => (list ?? []).map((each) => (each.id === closed.id ? closed : each)));
      toast.success(t('threadClosed'), closed.title);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(false);
      setClosing(null);
    }
  };

  const menu: MenuEntry[] = [];
  if (!thread && coordinator.enabled) {
    menu.push({ id: 'wake', label: t('wake'), icon: <AlarmClock size={14} aria-hidden="true" />, disabled: busy, onSelect: () => void wake(), testId: 'coordinator-wake' });
  }
  menu.push({ id: 'agent', label: tList('agentTitle'), icon: <SlidersHorizontal size={14} aria-hidden="true" />, onSelect: () => setAgentOpen(true), testId: 'coordinator-agent' });
  if (sessionId) {
    menu.push({
      id: 'session',
      label: t('openSession'),
      icon: <SquareTerminal size={14} aria-hidden="true" />,
      onSelect: () => router.push(`/workspace/${encodeURIComponent(workspaceId)}/agent-sessions/${encodeURIComponent(sessionId)}`),
      testId: 'coordinator-session',
    });
  }
  if (thread && !ended) {
    menu.push({ id: 'close', label: t('closeThread'), icon: <X size={14} aria-hidden="true" />, disabled: busy, onSelect: () => setClosing(thread), testId: 'thread-close' });
  }

  return (
    <SideSheet ref={sheet} label={t('of', { title })} className="work-coordinators-chat w-auto flex-1 phone:w-full" testId="coordinator-chat">
      <header className="work-coordinators-chat-head">
        {phone && (
          <Button size="icon" variant="ghost" onClick={onBack} aria-label={t('back')}>
            <ArrowLeft size={16} aria-hidden="true" />
          </Button>
        )}
        <div className="work-coordinators-chat-title">
          <h2>
            <StateSign state={now.sign} label={now.words} />
            <span className="own-direction" dir="auto">
              {title}
            </span>
          </h2>
          <button type="button" className="work-coordinators-agent touch-target" onClick={() => setAgentOpen(true)} title={tList('agentTitle')}>
            <AgentRecipe
              sessionId={sessionId}
              sessions={read}
              recipe={coordinator.recipe}
              inherits={coordinator.inherits}
              profiles={profiles}
              providers={providers}
            />
            <ChevronDown size={12} aria-hidden="true" />
          </button>
        </div>
        <Menu
          items={menu}
          align="end"
          testId="coordinator-menu"
          trigger={
            <Button size="icon" variant="ghost" aria-label={t('actions')}>
              <MoreHorizontal size={16} aria-hidden="true" />
            </Button>
          }
        />
      </header>
      <div className="work-coordinators-threads">
        <div ref={tabs} className="work-coordinators-tabs">
          <Tabs
            label={t('threads')}
            manual
            className="w-max border-b-0"
            value={threadId === null ? MAIN : String(threadId)}
            onChange={(id) => onThread(id === MAIN ? null : Number(id))}
            items={[
              { id: MAIN, label: t('main') },
              // An ended one shows while it is open.
              ...[...openThreads, ...(ended ? [thread] : [])].map((each) => ({
                id: String(each.id),
                label: (
                  <span className="work-coordinators-tab own-direction" dir="auto" data-testid={`thread-${each.id}`}>
                    {each.title}
                  </span>
                ),
                count: each.unread > 0 ? tList('fresh', { count: each.unread }) : undefined,
              })),
            ]}
          />
        </div>
        <Button size="sm" variant="ghost" onClick={() => setOpening(true)} disabled={!coordinator.enabled} data-testid="thread-new">
          <Plus size={14} aria-hidden="true" />
          <span className="phone:sr-only">{t('newThread')}</span>
        </Button>
        {endedThreads.length > 0 && (
          <Menu
            align="end"
            testId="threads-ended"
            label={t('endedCount', { count: endedThreads.length })}
            items={endedThreads.map((each) => ({
              id: String(each.id),
              label: each.title,
              shortcut: each.unread > 0 ? tList('fresh', { count: each.unread }) : undefined,
              checked: each.id === threadId,
              onSelect: () => onThread(each.id),
            }))}
          />
        )}
      </div>
      <div className="work-coordinators-notices">
        {now.reason && coordinator.enabled && <Notice tone="error">{now.reason}</Notice>}
        {threadsError && <LoadError onRetry={() => setThreadReads((n) => n + 1)}>{threadsError}</LoadError>}
        {ended && <Notice>{[thread.status === 'wrapped_up' ? t('wrappedUp') : t('closed'), thread.summary].filter(Boolean).join(': ')}</Notice>}
      </div>

      <ChatText chat={chat}>
        {chat.entries?.length === 0 &&
          (coordinator.enabled ? (
            <p className="work-coordinators-note">{t('empty')}</p>
          ) : (
            <EmptyState
              icon={<Bot size={24} aria-hidden="true" />}
              title={t('offTitle', { title })}
              description={t('offDetail')}
              action={
                <Button onClick={() => power.turn(coordinator, true)} disabled={power.busy === key} data-testid="coordinator-switch-on">
                  {tList('switchOn')}
                </Button>
              }
            />
          ))}
        <CoordinatorLog blocks={blocks} workspaceId={workspaceId} taskWorkspace={coordinator.workspace_id} />
      </ChatText>

      <footer className="work-coordinators-dock">
        {asked.length > 0 && (
          <div className="work-coordinators-cards">
            {asked.slice(0, CARDS).map((request) => (
              <RequestCard
                key={request.id}
                tone={request.may_approve ? 'need' : 'wait'}
                title={requestTitle(request)}
                reason={
                  <>
                    <RequestFrom request={request} workspaceId={workspaceId} projectNames={projectNames} />
                    {request.reason && <span className="work-coordinators-why">“{request.reason}”</span>}
                  </>
                }
                actions={answers.buttons(request)}
                data-testid={`chat-request-${request.id}`}
              >
                <RequestDetail request={request} />
              </RequestCard>
            ))}
            {asked.length > CARDS && <Link href={requestsHref}>{t('moreRequests', { count: asked.length - CARDS })}</Link>}
          </div>
        )}
        {ended ? (
          <p className="work-coordinators-note">{t('threadEnded')}</p>
        ) : coordinator.enabled ? (
          <Composer
            key={threadId ?? MAIN}
            onSend={async (text) => chat.note(await api.send(workspaceId, key, text, threadId))}
          />
        ) : (
          // The empty chat has the switch in its middle.
          (chat.entries?.length ?? 0) > 0 && (
            <div className="work-coordinators-off">
              <span>{t('offShort')}</span>
              <Button size="sm" onClick={() => power.turn(coordinator, true)} disabled={power.busy === key} data-testid="coordinator-switch-on">
                {tList('switchOn')}
              </Button>
            </div>
          )
        )}
      </footer>

      {opening && (
        <NewThreadDialog
          onClose={() => setOpening(false)}
          onOpen={async (subject, text) => {
            const made = await api.openThread(workspaceId, key, { title: subject, text });
            setThreads((list) => [...(list ?? []).filter((each) => each.id !== made.id), made]);
            setOpening(false);
            onThread(made.id);
          }}
        />
      )}
      {agentOpen && (
        <ProfileDialog
          coordinator={coordinator}
          title={title}
          profiles={profiles}
          onClose={() => setAgentOpen(false)}
          onSave={async (recipe) => {
            onChanged(await api.configure(workspaceId, key, coordinator.enabled, recipe));
            toast.success(tList('profileSaved'), title);
            setAgentOpen(false);
          }}
        />
      )}
      <ConfirmDialog
        open={closing !== null}
        title={t('closeTitle')}
        description={t('closeDetail')}
        confirmLabel={t('closeThread')}
        busy={busy}
        onConfirm={() => closing && void closeThread(closing)}
        onCancel={() => setClosing(null)}
      />
      {answers.dialog}
    </SideSheet>
  );
}

/** The text, which scrolls: to its end when it opens and when something comes, unless the person reads above. */
function ChatText({ chat, children }: { chat: ReturnType<typeof useCoordinatorChat>; children: React.ReactNode }) {
  const t = useTranslations('work.coordinators.chat');
  const log = useRef<HTMLDivElement>(null);
  const text = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  const top = useRef(0);
  // The person just pressed a line that opens or closes: the change of size in this frame is theirs.
  const toggled = useRef(false);
  const before = useRef({ first: 0, height: 0 });
  const entries = chat.entries;
  const first = entries?.[0]?.id ?? 0;
  const last = newestEntry(entries ?? []);
  const mine = entries?.at(-1)?.kind === 'you';

  const toEnd = (box: HTMLElement) => {
    box.scrollTop = box.scrollHeight;
    top.current = box.scrollTop;
  };
  const isNearEnd = (box: HTMLElement) => box.scrollHeight - box.scrollTop - box.clientHeight < NEAR_END;

  useLayoutEffect(() => {
    const box = log.current;
    if (!box) return;
    // Older entries came above: what the person reads keeps its place.
    if (before.current.first > first && first > 0) {
      box.scrollTop += box.scrollHeight - before.current.height;
      top.current = box.scrollTop;
    }
    before.current = { first, height: box.scrollHeight };
  }, [first, last]);
  useLayoutEffect(() => {
    const box = log.current;
    if (entries === null) atEnd.current = true; // another chat
    if (box && (atEnd.current || mine)) toEnd(box);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- at a new entry, not at each render
  }, [last, mine, entries === null]);
  useEffect(() => {
    const box = log.current;
    if (!box || !text.current || typeof ResizeObserver === 'undefined') return;
    const sizes = new ResizeObserver(() => {
      // A line that the person opened makes the text longer: what they read stays where it is.
      if (toggled.current) atEnd.current = isNearEnd(box);
      // A request card takes room from the text, or the text grows: the newest line stays in sight.
      else if (atEnd.current) toEnd(box);
      toggled.current = false;
      // Older entries are measured from here.
      before.current.height = box.scrollHeight;
    });
    sizes.observe(box);
    sizes.observe(text.current);
    return () => sizes.disconnect();
  }, []);

  return (
    <div
      ref={log}
      className="work-coordinators-log"
      role="log"
      aria-live="polite"
      aria-label={t('messages')}
      // The keyboard scrolls it.
      tabIndex={0}
      onScroll={(event) => {
        const box = event.currentTarget;
        // The browser tells of a scroll later, when the text can be longer: only a move up leaves the end.
        if (isNearEnd(box)) atEnd.current = true;
        else if (box.scrollTop < top.current) atEnd.current = false;
        top.current = box.scrollTop;
      }}
      onClick={(event) => {
        if (!(event.target as Element).closest('[aria-expanded]')) return;
        toggled.current = true;
        // The sizes are told at the end of the next frame. One that changed nothing leaves no mark for a later change.
        requestAnimationFrame(() => requestAnimationFrame(() => (toggled.current = false)));
      }}
      data-testid="coordinator-log"
    >
      <div ref={text} className="work-coordinators-text">
        {chat.error && <LoadError onRetry={chat.retry}>{chat.error}</LoadError>}
        {entries === null && !chat.error && (
          <SkeletonGroup label={t('loading')}>
            <Skeleton className="h-10 w-1/2" />
            <Skeleton className="h-24 w-full" />
          </SkeletonGroup>
        )}
        {chat.more && (
          <Button size="sm" variant="ghost" onClick={chat.loadOlder} disabled={chat.loadingOlder} className="self-center">
            {t('older')}
          </Button>
        )}
        {children}
      </div>
    </div>
  );
}

function Composer({ onSend }: { onSend: (text: string) => Promise<void> }) {
  const t = useTranslations('work.coordinators.chat');
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const send = async () => {
    const said = text.trim();
    if (!said || sending) return;
    setSending(true);
    setError(null);
    try {
      await onSend(said);
      setText('');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSending(false);
    }
  };
  return (
    <form
      className="agent-session-composer"
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      <Textarea
        aria-label={t('message')}
        value={text}
        maxLength={MAX_MESSAGE}
        rows={2}
        disabled={sending}
        placeholder={t('write')}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            void send();
          }
        }}
        data-testid="coordinator-message"
      />
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <div className="agent-session-composer-actions">
        <span className="agent-session-composer-hint">{t('sendKeys')}</span>
        <Button type="submit" size="icon" aria-label={t('send')} title={t('send')} disabled={sending || !text.trim()} data-testid="coordinator-send">
          {sending ? <Spinner size={14} /> : <ArrowUp size={16} aria-hidden="true" />}
        </Button>
      </div>
    </form>
  );
}
