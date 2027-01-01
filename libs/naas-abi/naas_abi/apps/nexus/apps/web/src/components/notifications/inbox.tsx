'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { AtSign, Bell, Bot, CheckCheck, Hand, Settings, ShieldAlert, type LucideIcon } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate, type Message, useText } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading, Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import {
  closeWait,
  fetchInboxPage,
  markRead,
  type InboxList,
  type NotificationCategory,
  type NotificationItem,
} from '@/lib/notifications/api';
import {
  applyClosed,
  applyClosedIds,
  applyPage,
  applyRead,
  emptyInbox,
  hasUnread,
  itemPath,
  timeAgo,
  type InboxState,
} from '@/lib/notifications/inbox-model';
import { cn } from '@/lib/utils';
import { mayLeave } from '@/lib/leave-guard';
import { useNotificationsStore } from '@/stores/notifications';

const CATEGORY_ICONS: Record<NotificationCategory, LucideIcon> = {
  needs_you: Hand,
  agent_finished: Bot,
  mentions: AtSign,
  security: ShieldAlert,
};

const SECTIONS: { list: InboxList; title: Message; empty: Message }[] = [
  { list: 'needs_you', title: msg('shell.notifications.needsYou'), empty: msg('shell.notifications.needsYouEmpty') },
  { list: 'recent', title: msg('shell.notifications.recent'), empty: msg('shell.notifications.recentEmpty') },
];

const messageOf = (error: unknown, fallback: Message) => (error instanceof Error ? error.message : translate(fallback));

/** Ages ("5 min ago") move on while the inbox is open. */
function useNow(intervalMs = 60_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs]);
  return now;
}

/**
 * The inbox: what waits for the user ("Needs you"), then the rest ("Recent"). Used by
 * the bell's drawer on desktop and by `/inbox` on a phone. It reads its lists again
 * when the server says they changed (the store's revision). ``onOpen``: an item was
 * opened (the drawer closes).
 */
export function Inbox({ onOpen, className }: { onOpen?: () => void; className?: string }) {
  const t = useTranslations('shell.notifications');
  const tCommon = useTranslations('common');
  const text = useText();
  const router = useRouter();
  const revision = useNotificationsStore((state) => state.revision);
  const unreadCount = useNotificationsStore((state) => state.counts?.unread ?? 0);
  const [inbox, setInbox] = useState<InboxState>(emptyInbox);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState<InboxList | null>(null);
  const [closing, setClosing] = useState<string | null>(null);
  const [markingAll, setMarkingAll] = useState(false);
  const now = useNow();
  // A later read wins over an earlier one still on its way.
  const readId = useRef(0);

  const reload = useCallback(async () => {
    const mine = ++readId.current;
    try {
      const [needsYou, recent] = await Promise.all([fetchInboxPage('needs_you'), fetchInboxPage('recent')]);
      if (mine !== readId.current) return;
      const closedIds = useNotificationsStore.getState().closedIds;
      setInbox((state) =>
        applyClosedIds(applyPage(applyPage(state, 'needs_you', needsYou), 'recent', recent), closedIds),
      );
      setLoadError(null);
    } catch (error) {
      if (mine === readId.current) setLoadError(messageOf(error, msg('shell.notifications.errors.load')));
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload, revision]);

  const loadMore = async (list: InboxList) => {
    const cursor = inbox[list].cursor;
    if (!cursor) return;
    setLoadingMore(list);
    try {
      const page = await fetchInboxPage(list, cursor);
      const closedIds = useNotificationsStore.getState().closedIds;
      setInbox((state) => applyClosedIds(applyPage(state, list, page, { more: true }), closedIds));
    } catch (error) {
      toast.error(messageOf(error, msg('shell.notifications.errors.loadMore')));
    } finally {
      setLoadingMore(null);
    }
  };

  /** To another page, and the panel closes; a page with changes that are not saved asks first. */
  const leaveTo = (path: string) =>
    mayLeave(() => {
      router.push(path);
      onOpen?.();
    });

  const open = async (item: NotificationItem) => {
    if (item.unread) {
      setInbox((state) => applyRead(state, { ids: [item.id] }));
      try {
        const answer = await markRead({ ids: [item.id] });
        useNotificationsStore.getState().setCounts(answer.counts);
      } catch {
        // The item still opens; the next read shows it unread again.
      }
    }
    const path = itemPath(item.link);
    if (!path) return;
    leaveTo(path);
  };

  const close = async (item: NotificationItem) => {
    setClosing(item.id);
    try {
      const closed = await closeWait(item.id);
      setInbox((state) => applyClosed(state, closed));
      void useNotificationsStore.getState().refresh();
    } catch (error) {
      toast.error(messageOf(error, msg('shell.notifications.errors.close')));
    } finally {
      setClosing(null);
    }
  };

  const markAllRead = async () => {
    setMarkingAll(true);
    try {
      const answer = await markRead({ all: true });
      setInbox((state) => applyRead(state, { all: true }));
      useNotificationsStore.getState().setCounts(answer.counts);
    } catch (error) {
      toast.error(messageOf(error, msg('shell.notifications.errors.markRead')));
    } finally {
      setMarkingAll(false);
    }
  };

  const loaded = inbox.needs_you.loaded && inbox.recent.loaded;
  const nothing = loaded && !inbox.needs_you.items.length && !inbox.recent.items.length;

  return (
    <div className={cn('flex min-h-0 flex-col', className)} data-testid="inbox">
      <div className="flex items-center justify-end gap-1 pb-2">
        <Button
          size="sm"
          variant="ghost"
          onClick={() => void markAllRead()}
          disabled={markingAll || (unreadCount === 0 && !hasUnread(inbox))}
        >
          {markingAll ? <Spinner size={14} /> : <CheckCheck size={14} />}
          {t('markAllRead')}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => leaveTo('/account/notifications')}
        >
          <Settings size={14} />
          {tCommon('settings')}
        </Button>
      </div>

      {!loaded && !loadError ? (
        <Loading label={t('loading')} />
      ) : !loaded && loadError ? (
        <EmptyState
          icon={<Bell size={20} />}
          title={t('loadFailed')}
          description={loadError}
          action={
            <Button size="sm" variant="secondary" onClick={() => void reload()}>
              {tCommon('tryAgain')}
            </Button>
          }
        />
      ) : nothing ? (
        <EmptyState icon={<Bell size={20} />} title={t('caughtUp')} description={t('caughtUpHint')} />
      ) : (
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto">
          {SECTIONS.map(({ list, title, empty }) => {
            const section = inbox[list];
            return (
              <section key={list} aria-label={text(title)} data-inbox-section={list}>
                <h3 className="px-1 pb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  {text(title)}
                  {section.items.length ? ` · ${section.items.length}${section.cursor ? '+' : ''}` : ''}
                </h3>
                {section.items.length ? (
                  <ul className="divide-y divide-border border-y border-border">
                    {section.items.map((item) => (
                      <InboxRow
                        key={item.id}
                        item={item}
                        now={now}
                        closing={closing === item.id}
                        onOpen={() => void open(item)}
                        onClose={() => void close(item)}
                      />
                    ))}
                  </ul>
                ) : (
                  <EmptyState title={text(empty)} className="py-6" />
                )}
                {section.cursor ? (
                  <div className="flex justify-center pt-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => void loadMore(list)}
                      disabled={loadingMore === list}
                    >
                      {loadingMore === list ? <Spinner size={14} /> : null}
                      {tCommon('loadMore')}
                    </Button>
                  </div>
                ) : null}
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
}

function InboxRow({
  item,
  now,
  closing,
  onOpen,
  onClose,
}: {
  item: NotificationItem;
  now: number;
  closing: boolean;
  onOpen: () => void;
  onClose: () => void;
}) {
  const t = useTranslations('shell.notifications');
  const tCommon = useTranslations('common');
  const Icon = CATEGORY_ICONS[item.category] ?? Bell;
  const age = timeAgo(item.created_at, now);
  return (
    <li className="flex items-start gap-2 py-1" data-inbox-item={item.id}>
      <button
        type="button"
        onClick={onOpen}
        className="flex min-w-0 flex-1 items-start gap-3 px-1 py-2 text-start hover:bg-muted/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
      >
        <Icon size={16} aria-hidden="true" className="mt-0.5 shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-2">
            <span className={cn('min-w-0 flex-1 truncate text-sm', item.unread ? 'font-semibold text-foreground' : 'text-foreground')}>
              {item.title}
            </span>
            {item.unread ? (
              <span className="h-2 w-2 shrink-0 rounded-full bg-primary" data-unread="">
                <span className="sr-only">{t('unread')}</span>
              </span>
            ) : null}
          </span>
          {item.body ? <span className="mt-0.5 line-clamp-2 block text-sm text-muted-foreground">{item.body}</span> : null}
          <span className="mt-1 flex flex-wrap gap-x-2 text-xs text-muted-foreground">
            {item.workspace_name ? <span className="truncate">{item.workspace_name}</span> : null}
            {age ? <span>{age}</span> : null}
          </span>
        </span>
      </button>
      {item.closable && item.open ? (
        <Button size="sm" variant="secondary" className="mt-1.5" onClick={onClose} disabled={closing}>
          {closing ? <Spinner size={14} /> : null}
          {tCommon('close')}
        </Button>
      ) : null}
    </li>
  );
}
