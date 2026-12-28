'use client';

import { useTranslations } from 'next-intl';
import { Menu, MenuBar } from '@/components/ui/menu';
import { useNavText } from '@/components/shell/nav-registry';
import { useStartNewChat } from '../lib/use-start-new-chat';

/**
 * The Chat section's app menu bar, sitting in the topnav through
 * `Header nav=`. File → New Chat does what the sidebar's New Chat button
 * (and Ctrl+I) does.
 */
export function ChatMenuBar() {
  const t = useTranslations('chat.menu');
  const tc = useTranslations('common');
  const nav = useNavText();
  const startNewChat = useStartNewChat();
  return (
    <MenuBar label={t('label')} title={nav.label('chat')} testId="chat-menu-bar">
      <Menu
        label={tc('file')}
        testId="chat-menu-file"
        itemTestIdPrefix="chat-menuitem-"
        items={[{ id: 'new-chat', label: t('newChat'), shortcut: 'Ctrl+I', onSelect: startNewChat }]}
      />
    </MenuBar>
  );
}
