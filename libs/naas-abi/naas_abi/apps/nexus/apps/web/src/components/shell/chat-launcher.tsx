'use client';

import { useEffect, useRef, useState } from 'react';
import { usePathname, useSearchParams } from 'next/navigation';
import { MessageSquare } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useMounted } from '@/hooks/use-mounted';
import { isRtlElement } from '@/i18n/bidi';
import { getFeatureForWorkspacePath } from '@/lib/feature-access';
import { cn } from '@/lib/utils';
import { useWorkspaceStore } from '@/stores/workspace';
import { isWorkspaceHome } from './home-route';
import { SHELL_OVERLAY } from './shell-drawer';

/** Distance of the corner buttons from the page's end and bottom edges (px). */
export const CORNER_GAP = 16;
/** The chat button's side (px). */
const SIZE = 44;
/** End offset for a page's own corner button, before the chat button (px). */
export const CHAT_LAUNCHER_INSET = CORNER_GAP + SIZE + 8;
/** Raised above a bottom toolbar of the page (a table's pagination is 52 px). */
const RAISED_BOTTOM = 80;

/**
 * The look of the floating corner buttons on Home (chat, Add widgets): dark as the Home
 * widgets in light mode, light in dark mode.
 */
export const CORNER_BUTTON_CLASS =
  'bg-black/55 text-white shadow-lg backdrop-blur-md transition-colors hover:bg-black/70 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary/60 dark:bg-white/85 dark:text-neutral-900 dark:hover:bg-white';

// A session's page (Agent sessions, and a repository's in Code) and an open task: each has a message box
// or the actions of the page in that corner. The chat stays in the top bar and under ⌘K.
const FULL_PAGE = /^\/workspace\/[^/]+\/(?:agent-sessions\/|code\/r\/[^/]+\/[^/]+\/sessions\/|work\/tasks\/)[^/]/;

/** Whether the launcher shows: not on a phone, not while the pane is open, not on Chat, not over a session or a task. */
export function showsChatLauncher(params: { isMobile: boolean; paneOpen: boolean; pathname: string | null; taskOpen?: boolean }): boolean {
  if (params.isMobile || params.paneOpen || params.taskOpen || FULL_PAGE.test(params.pathname || '')) return false;
  return getFeatureForWorkspacePath(params.pathname || '') !== 'chat';
}

/**
 * Whether the chat launcher is on the page now: mounted (the server knows no preference), not
 * hidden by the person (View › Right panel quick access), and `showsChatLauncher`. Home's Add
 * widgets button takes the corner when it is not.
 */
export function useChatLauncherShown(): boolean {
  const isMobile = useIsMobile();
  const pathname = usePathname();
  const paneOpen = useWorkspaceStore((s) => s.contextPanelOpen);
  const visible = useWorkspaceStore((s) => s.chatLauncherVisible);
  // The sheet of a task, beside the board of Work.
  const taskOpen = Boolean(useSearchParams()?.get('task')) && getFeatureForWorkspacePath(pathname || '') === 'work';
  const mounted = useMounted();
  return mounted && visible && showsChatLauncher({ isMobile, paneOpen, pathname, taskOpen });
}

/** On feature pages, follow the workspace theme like the other page controls. */
const PAGE_BUTTON_CLASS =
  'border border-border bg-card text-card-foreground shadow-lg transition-colors hover:bg-muted focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary/60';

const INTERACTIVE = 'button, a, input, select, textarea, [role="button"]';

/**
 * Whether something clickable of the page lies under the corner the button takes. A tablet
 * drawer and its backdrop cover the page and the button alike: they are not in its corner.
 */
function cornerTaken(button: HTMLElement): boolean {
  const host = button.parentElement;
  if (!host) return false;
  const box = host.getBoundingClientRect();
  // The corner is at the page's end: its right left to right, its left right to left.
  const rtl = isRtlElement(button);
  const inward = rtl ? 1 : -1;
  const end = rtl ? box.left + CORNER_GAP : box.right - CORNER_GAP;
  const bottom = box.bottom - CORNER_GAP;
  const points = [
    [end + inward * (SIZE / 2), bottom - SIZE / 2],
    [end + inward * (SIZE - 4), bottom - 4],
    [end + inward * 4, bottom - SIZE + 4],
  ];
  return points.some(([x, y]) =>
    document
      .elementsFromPoint(x, y)
      .some((el) => !button.contains(el) && !el.closest(SHELL_OVERLAY) && el.closest(INTERACTIVE) !== null),
  );
}

/**
 * The floating chat button in the bottom end corner of a workspace page: it opens the
 * Abi pane, as TopNav's pane toggle (and ⌘K) does, so that chatting is seen at a glance.
 * Hidden while the pane is open, on the Chat pages (they are the chat), on a phone
 * (its bottom bar has Chat) and when the person turned it off in View. It moves up when
 * the page has something clickable in that corner (a table's pagination); on Home it stays
 * in the corner, beside Add widgets (which takes the corner when it is hidden), and
 * the desk keeps widgets off the cells under both (`data-desk-corner`).
 */
export function ChatLauncher() {
  const t = useTranslations('shell.chatLauncher');
  const pathname = usePathname();
  const toggleContextPanel = useWorkspaceStore((s) => s.toggleContextPanel);
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const onHome = isWorkspaceHome(pathname, currentWorkspaceId);
  const [raised, setRaised] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const shown = useChatLauncherShown();

  useEffect(() => {
    setRaised(false);
    if (!shown || onHome) return;
    // Pages render their bottom toolbars after their data: look again for a moment.
    const check = () => {
      if (button.current) setRaised(cornerTaken(button.current));
    };
    check();
    const timer = window.setInterval(check, 1000);
    window.addEventListener('resize', check);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('resize', check);
    };
  }, [shown, onHome, pathname]);

  if (!shown) return null;

  return (
    <button
      ref={button}
      type="button"
      onClick={toggleContextPanel}
      title={t('title')}
      aria-label={t('open')}
      data-testid="chat-launcher"
      data-desk-corner={onHome || undefined}
      style={{ insetInlineEnd: CORNER_GAP, bottom: raised ? RAISED_BOTTOM : CORNER_GAP, width: SIZE, height: SIZE }}
      className={cn('absolute z-40 flex items-center justify-center', onHome ? CORNER_BUTTON_CLASS : PAGE_BUTTON_CLASS)}
    >
      <MessageSquare size={18} />
    </button>
  );
}
