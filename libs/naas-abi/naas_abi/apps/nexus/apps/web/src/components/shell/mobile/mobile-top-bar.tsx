'use client';

import { useEffect, useState, type ReactNode } from 'react';
import { ArrowLeft } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useRouter, usePathname } from 'next/navigation';
import { Dialog } from '@/components/ui/dialog';
import { mayLeave } from '@/lib/leave-guard';
import { useWorkspaceStore } from '@/stores/workspace';
import { isMobileChatThreadOpen, parseChatRoute } from '@/app/workspace/[workspaceId]/chat/lib/chat-route';
import { getWorkspacePath } from '../sidebar/utils';
import { WorkspaceMark, WorkspaceMarkFrame } from '../workspace-mark';
import { WorkspacesSection } from '../sidebar/workspaces-section';
import { useShellTitle } from '../shell-title';
import { resolveMobileTopBarTitle } from './mobile-top-bar-title';
import { AccountMenu } from '../account-menu';
import { NotificationBell } from '@/components/notifications/notification-bell';
import { toggleWorkspacesPanel } from '../toggle-workspaces-panel';
import { PHONE_TOP_INSET } from './safe-area';

type MobileTopBarProps = {
  /** Top-level tab chrome, or an immersive detail view (chat thread, file browser). */
  variant: 'top' | 'detail';
  /** Title for shell-owned views that mount no page Header (chat/files lists). */
  title?: string;
  /** Page-level actions for the current route, rendered on the right. */
  actions?: ReactNode;
  /** Override the default chat-list back target on detail views. */
  onDetailBack?: () => void;
  detailBackLabel?: string;
};

export function MobileTopBar({
  variant,
  title: titleOverride,
  actions,
  onDetailBack,
  detailBackLabel,
}: MobileTopBarProps) {
  const t = useTranslations('shell.mobile');
  const tc = useTranslations('common');
  const router = useRouter();
  const pathname = usePathname();
  const [mounted, setMounted] = useState(false);

  const workspaces = useWorkspaceStore((s) => s.workspaces);
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const workspacesOpen = useWorkspaceStore((s) => s.activePanelSection === 'workspaces');
  const closeWorkspacesPanel = useWorkspaceStore((s) => s.closeWorkspacesPanel);
  const activeConversationId = useWorkspaceStore((s) => s.activeConversationId);
  const mobilePendingChatSlug = useWorkspaceStore((s) => s.mobilePendingChatSlug);
  const conversations = useWorkspaceStore((s) => s.conversations);
  const setActiveConversation = useWorkspaceStore((s) => s.setActiveConversation);
  const setMobilePendingChatSlug = useWorkspaceStore((s) => s.setMobilePendingChatSlug);

  const { title: pageTitle } = useShellTitle();

  useEffect(() => setMounted(true), []);

  const currentWorkspace = mounted
    ? workspaces.find((w) => w.id === currentWorkspaceId) || null
    : null;

  const chatRoute = parseChatRoute(pathname);
  const isChatThread = isMobileChatThreadOpen(chatRoute, mobilePendingChatSlug);

  const threadTitle =
    conversations.find((c) => c.id === activeConversationId)?.title || t('newChat');

  const title = resolveMobileTopBarTitle({
    variant,
    titleOverride,
    pageTitle,
    threadTitle,
    workspaceName: currentWorkspace?.name,
    isChatThread,
  });

  // Replace rather than push: the list is where we came from, so stacking a
  // second entry would make hardware back bounce through the detail again.
  const handleBack = onDetailBack ?? (() => {
    setActiveConversation(null);
    setMobilePendingChatSlug(null);
    router.replace(getWorkspacePath(currentWorkspaceId, '/chat'));
  });

  return (
    <>
      {/* min-h, not h: the safe-area inset is padding inside the box, so a fixed
          height would swallow the row on notched devices in standalone mode. */}
      <header
        className="flex min-h-12 flex-shrink-0 items-center gap-2 border-b border-border/60 px-2"
        style={PHONE_TOP_INSET}
      >
        {variant === 'detail' ? (
          <button
            type="button"
            // The page can have changes that are not saved.
            onClick={() => mayLeave(handleBack)}
            className="flex h-9 w-9 flex-shrink-0 items-center justify-center text-foreground hover:bg-muted"
            aria-label={detailBackLabel ?? t('backToChats')}
          >
            <ArrowLeft size={20} />
          </button>
        ) : (
          <button
            type="button"
            onClick={toggleWorkspacesPanel}
            className="flex h-9 w-9 flex-shrink-0 items-center justify-center"
            title={currentWorkspace?.name || tc('workspace')}
            aria-label={tc('workspaces')}
            aria-expanded={workspacesOpen}
          >
            <WorkspaceMarkFrame
              backgroundColor={
                currentWorkspace?.theme?.logoUrl
                  ? undefined
                  : (currentWorkspace?.theme?.primaryColor || '#22c55e')
              }
              className="h-9 w-9"
            >
              <WorkspaceMark
                name={currentWorkspace?.name}
                icon={currentWorkspace?.icon}
                logoUrl={currentWorkspace?.theme?.logoUrl}
                logoEmoji={currentWorkspace?.theme?.logoEmoji}
                fallbackLetter="Z"
                letterClassName="text-sm font-bold text-white"
              />
            </WorkspaceMarkFrame>
          </button>
        )}

        <h1 dir="auto" className="min-w-0 flex-1 truncate text-base font-semibold own-direction">{title}</h1>

        {actions}

        {/* Bell and profile only on list / top-level tabs. Detail views stay immersive. */}
        {variant === 'top' && mounted && <NotificationBell placement="phone" />}
        {variant === 'top' && <AccountMenu placement="phone" />}
      </header>

      {workspacesOpen && (
        // data-org-branded: the dialog is a portal, outside the shell, where the radius token lives.
        <Dialog title={tc('workspaces')} flush onClose={closeWorkspacesPanel} data-org-branded="true">
          <div className="min-h-0 flex-1 overflow-hidden p-2">
            <WorkspacesSection onPicked={closeWorkspacesPanel} />
          </div>
        </Dialog>
      )}
    </>
  );
}
