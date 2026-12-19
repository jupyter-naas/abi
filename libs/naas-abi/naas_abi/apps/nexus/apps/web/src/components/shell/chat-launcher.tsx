'use client';

import { useEffect, useState } from 'react';
import { usePathname } from 'next/navigation';
import { MessageSquare } from 'lucide-react';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { getFeatureForWorkspacePath } from '@/lib/feature-access';
import { useWorkspaceStore } from '@/stores/workspace';

/**
 * The floating chat button at the bottom right of a workspace page: it opens the Abi
 * pane, as TopNav's pane toggle (and ⌘K) does, so that chatting is seen at a glance.
 * Hidden while the pane is open, on the Chat pages (they are the chat) and on a phone
 * (its bottom bar has Chat). Pages place their own corner buttons left of it
 * (`CHAT_LAUNCHER_INSET`).
 */
export function ChatLauncher() {
  const isMobile = useIsMobile();
  const pathname = usePathname();
  const contextPanelOpen = useWorkspaceStore((s) => s.contextPanelOpen);
  const toggleContextPanel = useWorkspaceStore((s) => s.toggleContextPanel);
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);

  if (!mounted || !showsChatLauncher({ isMobile, paneOpen: contextPanelOpen, pathname })) return null;

  return (
    <button
      type="button"
      onClick={toggleContextPanel}
      title="Chat with Abi (⌘K)"
      aria-label="Open the Abi chat pane"
      data-testid="chat-launcher"
      style={{ bottom: CHAT_LAUNCHER_BOTTOM }}
      className="absolute right-5 z-40 flex h-11 w-11 items-center justify-center border border-border/60 bg-background/70 text-foreground shadow-lg backdrop-blur-md transition-colors hover:bg-background/90 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary/50"
    >
      <MessageSquare size={18} />
    </button>
  );
}

/** Whether the launcher shows: not on a phone, not while the pane is open, not on Chat. */
export function showsChatLauncher(params: { isMobile: boolean; paneOpen: boolean; pathname: string | null }): boolean {
  if (params.isMobile || params.paneOpen) return false;
  return getFeatureForWorkspacePath(params.pathname || '') !== 'chat';
}

/** Above the bottom toolbars pages keep there (a table's pagination is 52 px). */
export const CHAT_LAUNCHER_BOTTOM = 80;
/** Right offset for a page's own corner button, left of the chat launcher (px). */
export const CHAT_LAUNCHER_INSET = 20 + 44 + 8;
