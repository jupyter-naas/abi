'use client';

import { useTranslations } from 'next-intl';
import { Menu, MenuBar } from '@/components/ui/menu';
import { useNavText } from '@/components/shell/nav-registry';

/** The Tasks app menu bar, sitting in the topnav through `Header nav=`. */
export function TasksMenuBar({ onNewTask, onSettings }: { onNewTask: () => void; onSettings: () => void }) {
  const t = useTranslations('tasks.menu');
  const tc = useTranslations('common');
  const tSidebar = useTranslations('shell.sidebar.tasks');
  const nav = useNavText();
  return (
    <MenuBar label={t('label')} title={nav.label('tasks')} testId="tasks-menu-bar">
      <Menu
        label={tc('file')}
        testId="tasks-menu-file"
        itemTestIdPrefix="tasks-menuitem-"
        items={[
          { id: 'new-task', label: tSidebar('newTask'), onSelect: onNewTask },
          { id: 'sep', kind: 'separator' },
          { id: 'settings', label: t('settings'), onSelect: onSettings },
        ]}
      />
    </MenuBar>
  );
}
