'use client';

import { createContext, useCallback, useContext, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { useIsomorphicLayoutEffect } from '@/hooks/use-isomorphic-layout-effect';
import { useWorkspaceStore } from '@/stores/workspace';

/**
 * The shell's rows of the View menu (the person's own choices, kept with their layout): every
 * workspace page has them. A page whose menu bar has a View menu adds them at its end
 * (`useWithShellViewItems`); on any other page TopNav shows a View menu of its own with them
 * (`ShellViewMenu`), so there is one View menu on every page, never two.
 */

/** Tells TopNav that the page's menu bar has the shell's rows; returns the cleanup. */
type Claim = () => () => void;

const ShellViewClaimContext = createContext<Claim | null>(null);

export const ShellViewClaimProvider = ShellViewClaimContext.Provider;

/** TopNav's side: whether a page's View menu holds the shell's rows, and the claim to hand down. */
export function useShellViewClaims(): { claimed: boolean; claim: Claim } {
  const [claims, setClaims] = useState(0);
  const claim = useCallback<Claim>(() => {
    setClaims((count) => count + 1);
    return () => setClaims((count) => count - 1);
  }, []);
  return { claimed: claims > 0, claim };
}

/** The shell's View rows: Right panel quick access (the floating chat button), ticked when on. */
function useShellViewItems(): MenuEntry[] {
  const t = useTranslations('shell.viewMenu');
  const visible = useWorkspaceStore((s) => s.chatLauncherVisible);
  const toggle = useWorkspaceStore((s) => s.toggleChatLauncher);
  return [
    {
      id: 'chat-launcher',
      label: t('chatLauncher'),
      title: t('chatLauncherHint'),
      checked: visible,
      onSelect: toggle,
      testId: 'view-menuitem-chat-launcher',
    },
  ];
}

/**
 * A page's View rows followed by the shell's, after a separator. Calling it tells TopNav not to
 * show its own View menu (claimed before paint, so the two never show in the same frame).
 */
export function useWithShellViewItems(items: MenuEntry[]): MenuEntry[] {
  const claim = useContext(ShellViewClaimContext);
  useIsomorphicLayoutEffect(() => claim?.(), [claim]);
  const shell = useShellViewItems();
  return items.length > 0 ? [...items, { kind: 'separator', id: 'shell-view-separator' }, ...shell] : shell;
}

/** TopNav's View menu, on the pages whose menu bar has none. */
export function ShellViewMenu() {
  const tc = useTranslations('common');
  const items = useShellViewItems();
  return <Menu label={tc('view')} items={items} testId="shell-menu-view" />;
}
