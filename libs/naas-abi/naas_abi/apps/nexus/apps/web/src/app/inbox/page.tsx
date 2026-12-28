'use client';

import { useRouter } from 'next/navigation';
import { AlertCircle, ArrowLeft, BellOff } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Inbox } from '@/components/notifications/inbox';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { useNotificationsStore } from '@/stores/notifications';

/** The inbox on a phone (the bell of the mobile top bar opens it); a push with no link lands here. */
export default function InboxPage() {
  const tCommon = useTranslations('common');
  const t = useTranslations('shell.notifications');
  const router = useRouter();
  const status = useNotificationsStore((state) => state.status);
  const refresh = useNotificationsStore((state) => state.refresh);

  const back = () => {
    if (window.history.length > 1) router.back();
    else router.push('/');
  };

  return (
    <div className="flex h-[100dvh] flex-col bg-background">
      <header
        className="flex min-h-12 flex-shrink-0 items-center gap-2 border-b border-border/60 px-2"
        style={{ paddingTop: 'env(safe-area-inset-top, 0px)' }}
      >
        <button
          type="button"
          onClick={back}
          className="flex h-9 w-9 flex-shrink-0 items-center justify-center text-foreground hover:bg-muted"
          aria-label={tCommon('back')}
        >
          <ArrowLeft size={20} />
        </button>
        <h1 className="min-w-0 flex-1 truncate text-base font-semibold">{t('title')}</h1>
      </header>
      <main
        className="mx-auto flex min-h-0 w-full max-w-2xl flex-1 flex-col px-3 pt-2"
        style={{ paddingBottom: 'env(safe-area-inset-bottom, 0px)' }}
      >
        {status === 'on' ? (
          <Inbox className="flex-1" />
        ) : status === 'off' ? (
          <EmptyState
            icon={<BellOff size={20} />}
            title={t('notOffered')}
            description={t('notOfferedHint')}
          />
        ) : status === 'error' ? (
          <EmptyState
            icon={<AlertCircle size={20} />}
            title={t('loadFailed')}
            description={t('noAnswer')}
            action={
              <Button size="sm" variant="secondary" onClick={() => void refresh()}>
                {tCommon('tryAgain')}
              </Button>
            }
          />
        ) : (
          <Loading />
        )}
      </main>
    </div>
  );
}
