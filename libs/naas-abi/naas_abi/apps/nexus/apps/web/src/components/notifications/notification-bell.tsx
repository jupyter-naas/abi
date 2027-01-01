'use client';

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { Bell } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { CountBadge } from '@/components/ui/badge';
import { Dialog } from '@/components/ui/dialog';
import { mayLeave } from '@/lib/leave-guard';
import { bellView } from '@/lib/notifications/inbox-model';
import { cn } from '@/lib/utils';
import { selectNotificationsOn, useNotificationsStore } from '@/stores/notifications';
import { Inbox } from './inbox';

export const INBOX_PATH = '/inbox';

/**
 * The bell: the open waits as a count, unread items as a dot. Hidden when the platform
 * does not offer notifications. ``desktop`` opens the inbox in a panel on the right;
 * ``phone`` goes to the inbox page.
 */
export function NotificationBell({ placement }: { placement: 'desktop' | 'phone' }) {
  const t = useTranslations('shell.notifications');
  const router = useRouter();
  const on = useNotificationsStore(selectNotificationsOn);
  const counts = useNotificationsStore((state) => state.counts);
  const [open, setOpen] = useState(false);

  if (!on) return null;
  const view = bellView(counts);
  const phone = placement === 'phone';

  return (
    <>
      <button
        type="button"
        onClick={() => (phone ? mayLeave(() => router.push(INBOX_PATH)) : setOpen(true))}
        className={cn(
          'relative flex shrink-0 items-center justify-center transition-all hover:bg-muted hover:text-foreground',
          phone ? 'h-9 w-9 text-foreground' : 'h-7 w-7 rounded-md',
          !phone && (open ? 'text-foreground' : 'text-muted-foreground')
        )}
        title={view.label}
        aria-label={view.label}
        aria-haspopup={phone ? undefined : 'dialog'}
        aria-expanded={phone ? undefined : open}
        data-testid="notification-bell"
      >
        <Bell size={phone ? 18 : 14} />
        {view.count || view.dot ? <CountBadge count={view.count} /> : null}
      </button>
      {!phone ? (
        <Dialog open={open} side="end" size="md" title={t('title')} onClose={() => setOpen(false)}>
          <Inbox onOpen={() => setOpen(false)} />
        </Dialog>
      ) : null}
    </>
  );
}
