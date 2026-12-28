'use client';

/**
 * One coordinator's chat: its log (oldest first, a "New" line above what was unread when it
 * opened), Send and Wake; its threads: open a thread on a subject, write in it, close it, and
 * read an ended one (read only). A message wakes the coordinator, or the thread's agent.
 *
 * While the coordinator is off, the routes refuse a message (422): the composer says so.
 * A coordinator is personal: only its person reads it and writes to it.
 */
import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { AlarmClock, ArrowLeft, MessagesSquare, Plus, Send, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { dateTime, formatter } from '@/i18n/format';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { errorMessage } from '@/lib/work/api';
import {
  MAX_MESSAGE,
  MAX_THREAD_TITLE,
  coordinatorState,
  entryAuthor,
  firstUnread,
  keptSession,
  threadEnded,
  type Coordinator,
  type CoordinatorsApi,
  type CoordinatorThread,
} from '@/lib/work/coordinators';
import { StateBadge } from './coordinator-list';
import { useCoordinatorChat } from './use-coordinator-chat';

function time(at: string): string {
  const date = new Date(at);
  return dateTime(formatter(), at) || at;
}

export function CoordinatorChat({
  workspaceId,
  api,
  coordinator,
  title,
  threadId,
  turn,
  onThread,
  onChanged,
}: {
  workspaceId: string;
  api: CoordinatorsApi;
  coordinator: Coordinator;
  /** Its name for its person (`coordinatorTitle`). */
  title: string;
  /** The thread open, or null for the main chat. */
  threadId: number | null;
  /** Goes up at each change of a chat: the log and the threads are read again. */
  turn: number;
  onThread: (threadId: number | null) => void;
  onChanged: (coordinator: Coordinator) => void;
}) {
  const tr = useTranslations('work.coordinators.chat');
  const key = coordinator.key;
  const [threads, setThreads] = useState<CoordinatorThread[] | null>(null);
  const [threadsError, setThreadsError] = useState<string | null>(null);
  const [opening, setOpening] = useState(false);
  const [closing, setClosing] = useState<CoordinatorThread | null>(null);
  const [busy, setBusy] = useState(false);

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
  }, [api, workspaceId, key, turn]);

  const thread = threadId === null ? null : (threads ?? []).find((t) => t.id === threadId) ?? null;
  const ended = thread !== null && threadEnded(thread);
  const view = coordinatorState(thread ? { ...thread, enabled: coordinator.enabled } : coordinator);
  const open = (threads ?? []).filter((t) => !threadEnded(t));
  const done = (threads ?? []).filter((t) => threadEnded(t));

  const wake = async () => {
    setBusy(true);
    try {
      onChanged(await api.wake(workspaceId, key));
      toast.success(tr('woken'), title);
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
      setThreads((list) => (list ?? []).map((t) => (t.id === closed.id ? closed : t)));
      toast.success(tr('threadClosed'), closed.title);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(false);
      setClosing(null);
    }
  };

  return (
    <section className="work-coordinator-chat" aria-label={tr('of', { title })} data-testid="coordinator-chat">
      <header className="work-coordinator-chat-header">
        {thread ? (
          <Button size="sm" variant="ghost" onClick={() => onThread(null)} aria-label={tr('back')}>
            <ArrowLeft size={14} aria-hidden="true" />
          </Button>
        ) : null}
        <div className="min-w-0 flex-1">
          <h2 className="work-coordinators-title">{thread ? thread.title : title}</h2>
          {thread ? (
            <span className="work-coordinators-meta">
              {tr('threadOf', { title })}
              {ended ? ` · ${thread.status === 'wrapped_up' ? tr('wrappedUp') : tr('closed')}` : ''}
            </span>
          ) : null}
        </div>
        <StateBadge view={view} />
        {!thread && coordinator.enabled && (
          <Button size="sm" variant="secondary" onClick={() => void wake()} disabled={busy} data-testid="coordinator-wake">
            <AlarmClock size={14} aria-hidden="true" />
            {tr('wake')}
          </Button>
        )}
        {thread && !ended && (
          <Button size="sm" variant="secondary" onClick={() => setClosing(thread)} disabled={busy} data-testid="thread-close">
            <X size={14} aria-hidden="true" />
            {tr('closeThread')}
          </Button>
        )}
      </header>
      {view.reason && <Notice tone="error">{view.reason}</Notice>}
      {thread && thread.summary && ended && <Notice>{thread.summary}</Notice>}

      {!thread && (
        <div className="work-coordinator-threads" aria-label={tr('threads')}>
          <div className="work-coordinator-threads-head">
            <MessagesSquare size={14} aria-hidden="true" />
            <span>{tr('threads')}</span>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setOpening(true)}
              disabled={!coordinator.enabled}
              data-testid="thread-new"
            >
              <Plus size={14} aria-hidden="true" />
              {tr('newThread')}
            </Button>
          </div>
          {threadsError && <Notice tone="error">{threadsError}</Notice>}
          {threads && threads.length === 0 && <p className="work-coordinators-meta">{tr('noThread')}</p>}
          {[...open, ...done].map((t) => (
            <button
              key={t.id}
              type="button"
              className="work-coordinator-thread"
              onClick={() => onThread(t.id)}
              data-ended={threadEnded(t) || undefined}
              data-testid={`thread-${t.id}`}
            >
              <span className="truncate">{t.title}</span>
              {t.unread > 0 && <Badge variant="primary">{t.unread}</Badge>}
              {threadEnded(t) && <Badge variant="outline">{tr('ended')}</Badge>}
            </button>
          ))}
        </div>
      )}

      <ChatLog
        workspaceId={workspaceId}
        api={api}
        coordinatorKey={key}
        threadId={threadId}
        turn={turn}
        readOnly={ended}
        enabled={coordinator.enabled}
      />

      {opening && (
        <NewThreadDialog
          onClose={() => setOpening(false)}
          onOpen={async (title, text) => {
            const made = await api.openThread(workspaceId, key, { title, text });
            setThreads((list) => [...(list ?? []).filter((t) => t.id !== made.id), made]);
            setOpening(false);
            onThread(made.id);
          }}
        />
      )}
      <ConfirmDialog
        open={closing !== null}
        title={tr('closeTitle')}
        description={tr('closeDetail')}
        confirmLabel={tr('closeThread')}
        busy={busy}
        onConfirm={() => closing && void closeThread(closing)}
        onCancel={() => setClosing(null)}
      />
    </section>
  );
}

function ChatLog({
  workspaceId,
  api,
  coordinatorKey,
  threadId,
  turn,
  readOnly,
  enabled,
}: {
  workspaceId: string;
  api: CoordinatorsApi;
  coordinatorKey: string;
  threadId: number | null;
  turn: number;
  readOnly: boolean;
  enabled: boolean;
}) {
  const tr = useTranslations('work.coordinators.chat');
  const tCommon = useTranslations('common');
  const chat = useCoordinatorChat(api, workspaceId, coordinatorKey, threadId, turn);
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  // The log scrolls itself to its newest entry; never the page around it.
  const log = useRef<HTMLDivElement>(null);
  const unreadAt = useMemo(
    () => (chat.entries && chat.markAt !== null ? firstUnread(chat.entries, chat.markAt) : null),
    [chat.entries, chat.markAt],
  );
  const count = chat.entries?.length ?? 0;
  useEffect(() => {
    const box = log.current;
    if (box) box.scrollTop = box.scrollHeight;
  }, [count]);

  const send = async () => {
    const said = text.trim();
    if (!said) return;
    setSending(true);
    setSendError(null);
    try {
      chat.note(await api.send(workspaceId, coordinatorKey, said, threadId));
      setText('');
    } catch (err) {
      setSendError(errorMessage(err));
    } finally {
      setSending(false);
    }
  };

  return (
    <>
      <div ref={log} className="work-coordinator-log" role="log" aria-live="polite" data-testid="coordinator-log">
        {chat.error && <Notice tone="error">{chat.error}</Notice>}
        {chat.entries === null && !chat.error && <Loading label={tr('loading')} />}
        {chat.more && (
          <Button size="sm" variant="ghost" onClick={chat.loadOlder} disabled={chat.loadingOlder}>
            {tr('older')}
          </Button>
        )}
        {chat.entries?.length === 0 && <p className="work-coordinators-meta">{tr('empty')}</p>}
        {chat.entries?.map((entry) => (
          <Fragment key={entry.id}>
            {entry.id === unreadAt && (
              <div className="work-coordinator-unread" role="separator" aria-label={tCommon('new')} data-testid="unread-mark">
                <span>{tCommon('new')}</span>
              </div>
            )}
            <article className="work-coordinator-entry" data-kind={entry.kind}>
              <header>
                <span className="work-coordinator-entry-author">{entryAuthor(entry)}</span>
                <time dateTime={entry.at}>{time(entry.at)}</time>
                {entry.task_id !== null && <span className="work-coordinators-meta">{tr('task', { id: entry.task_id })}</span>}
              </header>
              <p>{entry.text}</p>
              {keptSession(entry) && (
                <Link
                  className="work-coordinators-link"
                  href={`/workspace/${encodeURIComponent(workspaceId)}/agent-sessions/${encodeURIComponent(keptSession(entry) ?? '')}`}
                >
                  {tr('oldSession')}
                </Link>
              )}
            </article>
          </Fragment>
        ))}
      </div>
      {readOnly ? (
        <Notice>{tr('threadEnded')}</Notice>
      ) : (
        <form
          className="work-coordinator-composer"
          onSubmit={(e) => {
            e.preventDefault();
            void send();
          }}
        >
          <Textarea
            aria-label={tr('message')}
            value={text}
            maxLength={MAX_MESSAGE}
            rows={2}
            disabled={!enabled || sending}
            placeholder={enabled ? tr('write') : tr('switchOnFirst')}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                e.preventDefault();
                void send();
              }
            }}
            data-testid="coordinator-message"
          />
          <Button type="submit" disabled={!enabled || sending || !text.trim()} data-testid="coordinator-send">
            <Send size={14} aria-hidden="true" />
            {tr('send')}
          </Button>
          {sendError && (
            <p role="alert" className="text-sm text-destructive">
              {sendError}
            </p>
          )}
        </form>
      )}
    </>
  );
}

function NewThreadDialog({ onClose, onOpen }: { onClose: () => void; onOpen: (title: string, text: string) => Promise<void> }) {
  const tr = useTranslations('work.coordinators.chat');
  const tCommon = useTranslations('common');
  const [title, setTitle] = useState('');
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ready = title.trim().length > 0 && text.trim().length > 0 && !busy;
  const submit = async () => {
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      await onOpen(title.trim(), text.trim());
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };
  return (
    <Dialog
      title={tr('newThread')}
      description={tr('newThreadDetail')}
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!busy}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            {tCommon('cancel')}
          </Button>
          <Button onClick={() => void submit()} disabled={!ready} data-testid="thread-open">
            {tr('openThread')}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={tr('subject')} htmlFor="thread-title">
          <Input
            id="thread-title"
            value={title}
            maxLength={MAX_THREAD_TITLE}
            onChange={(e) => setTitle(e.target.value)}
            data-testid="thread-title"
          />
        </Field>
        <Field label={tr('firstMessage')} htmlFor="thread-text">
          <Textarea
            id="thread-text"
            rows={4}
            value={text}
            maxLength={MAX_MESSAGE}
            onChange={(e) => setText(e.target.value)}
            data-testid="thread-text"
          />
        </Field>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
      </div>
    </Dialog>
  );
}
