'use client';

/**
 * Asks before a person leaves the page with changes that are not saved: by a link (the page's or the
 * side menu's), by a menu of the shell (`mayLeave`), or by a reload (the browser's own question).
 */
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { setLeaveGuard } from '@/lib/leave-guard';

/**
 * The link that the click follows to another page of the app in this tab; null for any other click.
 * `pageParam`: the query parameter that chooses the page, where the path alone does not.
 */
export function leavingLink(event: MouseEvent, here: Location = window.location, pageParam?: string): URL | null {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null;
  const link = (event.target as Element | null)?.closest?.('a[href]') as HTMLAnchorElement | null;
  if (!link || (link.target && link.target !== '_self') || link.hasAttribute('download')) return null;
  const url = new URL(link.href, here.href);
  if (url.origin !== here.origin) return null;
  const samePage =
    url.pathname === here.pathname &&
    (!pageParam || url.searchParams.get(pageParam) === new URLSearchParams(here.search).get(pageParam));
  return samePage ? null : url;
}

export function LeaveGuard({ on, pageParam }: { on: boolean; pageParam?: string }) {
  const t = useTranslations('ui.leaveGuard');
  const router = useRouter();
  const [go, setGo] = useState<(() => void) | null>(null);

  useEffect(() => {
    if (!on) return;
    const removeGuard = setLeaveGuard((next) => setGo(() => next));
    const onUnload = (event: BeforeUnloadEvent) => event.preventDefault();
    // Before the link's own handler: Next would start the navigation.
    const onClick = (event: MouseEvent) => {
      const url = leavingLink(event, window.location, pageParam);
      if (!url) return;
      event.preventDefault();
      event.stopPropagation();
      setGo(() => () => router.push(`${url.pathname}${url.search}${url.hash}`));
    };
    window.addEventListener('beforeunload', onUnload);
    document.addEventListener('click', onClick, true);
    return () => {
      removeGuard();
      window.removeEventListener('beforeunload', onUnload);
      document.removeEventListener('click', onClick, true);
    };
  }, [on, router, pageParam]);

  return (
    <ConfirmDialog
      open={go !== null}
      title={t('title')}
      description={t('detail')}
      confirmLabel={t('leave')}
      cancelLabel={t('stay')}
      onConfirm={() => {
        setGo(null);
        go?.();
      }}
      onCancel={() => setGo(null)}
    />
  );
}
