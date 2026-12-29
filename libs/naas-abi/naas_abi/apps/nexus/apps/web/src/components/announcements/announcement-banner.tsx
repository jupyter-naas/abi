'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import dynamic from 'next/dynamic';
import { usePathname } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { ChevronRight, X } from 'lucide-react';
import { usePoll } from '@/app/settings/system/use-poll';
import { toast } from '@/components/ui/toast';
import { useIsomorphicLayoutEffect } from '@/hooks/use-isomorphic-layout-effect';
import { failureText, msg } from '@/i18n/message';
import {
  announcementScope,
  closeAnnouncement,
  onAnnouncementsChanged,
  readCurrentAnnouncements,
  type CurrentAnnouncement,
} from '@/lib/announcements';
import { selectSession, useAuthStore } from '@/stores/auth';
import { AnnouncementBar } from './announcement-bar';

// Loaded once Details opens: the banner is on every page, the dialog and Markdown are not.
const AnnouncementDetails = dynamic(() => import('./announcement-details'));

/** Between two reads: a published announcement shows, and an ended one leaves, within a minute. */
export const READ_EVERY_MS = 45_000;

/** What is on for the open page, read again on a timer, on the return to the tab and after a change here. */
function useCurrentAnnouncements() {
  const pathname = usePathname();
  const session = useAuthStore(selectSession);
  const viewed = useAuthStore((s) => s.view?.workspace.id);
  // A view ("View as") is held to its workspace, whatever the page.
  const scope = viewed ? `workspace_id=${encodeURIComponent(viewed)}` : announcementScope(pathname);
  // Until the new page's own answer, the banner stays as it was: no blink between two pages.
  const [items, setItems] = useState<CurrentAnnouncement[]>([]);
  const [reads, setReads] = useState(0);

  usePoll(
    async (signal) => {
      const found = await readCurrentAnnouncements(scope);
      // A read that failed changes nothing.
      if (found && !signal.aborted) setItems(found);
    },
    READ_EVERY_MS,
    Boolean(session),
    [session, scope, reads],
  );

  useEffect(() => {
    const again = () => setReads((count) => count + 1);
    const onReturn = () => {
      if (!document.hidden) again();
    };
    document.addEventListener('visibilitychange', onReturn);
    const off = onAnnouncementsChanged(again);
    return () => {
      document.removeEventListener('visibilitychange', onReturn);
      off();
    };
  }, []);

  // Nothing of one person's is shown to the next.
  useEffect(() => () => setItems([]), [session]);

  const remove = useCallback((id: string) => setItems((now) => now.filter((item) => item.id !== id)), []);
  return { items, remove, viewing: viewed !== undefined };
}

/**
 * The banner of the announcements (#2366), on every page of every shell (it is in the root layout,
 * under the banner of a view): one line, the most severe first, the others one click away. An info
 * or a warning can be closed; a critical one stays until it ends. In a view nothing is closed on
 * behalf of the person viewed.
 */
export function AnnouncementBanner() {
  const t = useTranslations('shell.announcements');
  const { items, remove, viewing } = useCurrentAnnouncements();
  const [openedId, setOpenedId] = useState<string | null>(null);
  const [details, setDetails] = useState(false);
  const [cut, setCut] = useState(false);
  const title = useRef<HTMLSpanElement>(null);

  // The one the person went to, while it is on; else the first.
  const index = Math.max(0, items.findIndex((item) => item.id === openedId));
  const shown = items.at(index);
  const on = shown !== undefined;

  // The page starts below the banner (`globals.css`, "Banners").
  useIsomorphicLayoutEffect(() => {
    if (!on) return;
    document.documentElement.setAttribute('data-announcement', '');
    return () => document.documentElement.removeAttribute('data-announcement');
  }, [on]);

  // A title that does not fit is read whole in Details.
  useEffect(() => {
    const node = title.current;
    if (!node) return;
    const measure = () => setCut(node.scrollWidth > node.clientWidth);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [shown?.id, shown?.title]);

  if (!shown) return null;

  const next = () => setOpenedId(items[(index + 1) % items.length].id);
  const close = async () => {
    setOpenedId(null);
    remove(shown.id);
    try {
      await closeAnnouncement(shown);
    } catch (reason) {
      // It shows again at the next read.
      toast.error(failureText(reason, msg('shell.announcements.closeFailed')));
    }
  };

  return (
    <div role="region" aria-label={t('label')} data-announcement-banner="">
      <AnnouncementBar type={shown.type} title={shown.title} titleRef={title} live className="announcement-banner">
        {shown.message || cut ? (
          <button
            type="button"
            className="announcement-action announcement-details"
            data-action="details"
            onClick={() => setDetails(true)}
          >
            {t('details')}
          </button>
        ) : null}
        {items.length > 1 ? (
          <button type="button" className="announcement-action" data-action="next" title={t('next')} onClick={next}>
            <span className="sr-only">{t('next')} </span>
            <bdi>{t('position', { position: index + 1, total: items.length })}</bdi>
            <ChevronRight size={14} aria-hidden="true" />
          </button>
        ) : null}
        {shown.type !== 'critical' && !viewing ? (
          <button
            type="button"
            className="announcement-action touch-target"
            data-action="close"
            aria-label={t('close')}
            title={t('close')}
            onClick={() => void close()}
          >
            <X size={16} aria-hidden="true" />
          </button>
        ) : null}
      </AnnouncementBar>
      {details ? <AnnouncementDetails announcement={shown} onClose={() => setDetails(false)} /> : null}
    </div>
  );
}
