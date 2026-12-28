'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import dynamic from 'next/dynamic';
import { usePathname } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { ChevronRight, X } from 'lucide-react';
import { Dialog } from '@/components/ui/dialog';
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
import { ANNOUNCEMENT_ICONS, AnnouncementBar } from './announcement-bar';

// Read only once Details opens: the banner is on every page, Markdown is not.
const AnnouncementMessage = dynamic(() => import('./announcement-message'));

/** Between two reads: a published announcement shows, and an ended one leaves, within a minute. */
export const READ_EVERY_MS = 45_000;

/** What is on for the open page, read again on a timer, on the return to the tab and after a change here. */
function useCurrentAnnouncements() {
  const pathname = usePathname();
  const session = useAuthStore(selectSession);
  const viewed = useAuthStore((s) => s.view?.workspace.id);
  // A view ("View as") is held to its workspace, whatever the page.
  const scope = viewed ? `workspace_id=${encodeURIComponent(viewed)}` : announcementScope(pathname);
  const [found, setFound] = useState<{ scope: string; items: CurrentAnnouncement[] } | null>(null);

  useEffect(() => {
    if (!session) {
      setFound(null);
      return;
    }
    let gone = false;
    let last = 0;
    const read = async () => {
      const mine = ++last;
      const items = await readCurrentAnnouncements(scope);
      // A read that failed changes nothing; an older answer never replaces a newer one.
      if (!gone && items && mine === last) setFound({ scope, items });
    };
    const readIfVisible = () => {
      if (document.visibilityState !== 'hidden') void read();
    };
    void read();
    const timer = window.setInterval(readIfVisible, READ_EVERY_MS);
    document.addEventListener('visibilitychange', readIfVisible);
    const off = onAnnouncementsChanged(() => void read());
    return () => {
      gone = true;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', readIfVisible);
      off();
    };
  }, [session, scope]);

  const remove = useCallback(
    (id: string) => setFound((now) => now && { ...now, items: now.items.filter((item) => item.id !== id) }),
    [],
  );
  // Until the new page's own answer, the banner stays as it was: no blink between two pages.
  return { items: session ? (found?.items ?? []) : [], remove, viewing: viewed !== undefined };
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
  const Icon = ANNOUNCEMENT_ICONS[shown.type];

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
      {details ? (
        <Dialog
          title={shown.title}
          size="sm"
          icon={<Icon size={18} aria-hidden="true" />}
          tone={shown.type === 'critical' ? 'danger' : 'neutral'}
          onClose={() => setDetails(false)}
        >
          {shown.message ? <AnnouncementMessage>{shown.message}</AnnouncementMessage> : null}
        </Dialog>
      ) : null}
    </div>
  );
}
