'use client';

import { useTranslations } from 'next-intl';
import { Menu, MenuBar, type MenuEntry } from '@/components/ui/menu';
import { useNavText } from '@/components/shell/nav-registry';
import { useWithShellViewItems } from '@/components/shell/shell-view-menu';
import { useWorkspaceStore } from '@/stores/workspace';
import type { HomeFileMenuRow } from '../home-desk-nav';

/**
 * The Home section's app menu bar, sitting in the topnav through
 * `Header nav=`. File lists the same destinations as the desk; Edit holds
 * the wallpaper and the widgets; View, the person's floating corner buttons
 * (chat, and Add widgets for those who edit the widgets).
 */
export function HomeMenuBar({
  fileMenuRows,
  canEditBackground,
  onEditBackground,
  onEditWidgets,
}: {
  fileMenuRows: HomeFileMenuRow[];
  /** Workspace owners and admins only; others see the item greyed. */
  canEditBackground: boolean;
  onEditBackground: () => void;
  /** Home widgets' edit mode; same rights as the wallpaper. */
  onEditWidgets: () => void;
}) {
  const t = useTranslations('home.menu');
  const tc = useTranslations('common');
  const nav = useNavText();
  const addWidgetsVisible = useWorkspaceStore((s) => s.homeAddWidgetsVisible);
  const toggleAddWidgets = useWorkspaceStore((s) => s.toggleHomeAddWidgets);
  // The shell's rows, then Add widgets under the chat one (for those who edit the widgets).
  const viewItems: MenuEntry[] = [
    ...useWithShellViewItems([]),
    ...(canEditBackground ? [{
      id: 'add-widgets-button',
      label: t('addWidgetsButton'),
      title: t('addWidgetsButtonHint'),
      checked: addWidgetsVisible,
      onSelect: toggleAddWidgets,
      testId: 'home-menuitem-add-widgets-button',
    }] : []),
  ];
  const fileItems: MenuEntry[] = fileMenuRows.some((row) => row.kind === 'item')
    ? fileMenuRows.map((row) =>
        row.kind === 'separator' ? row : { id: row.id, label: row.label, onSelect: row.navigate })
    : [{ id: 'no-items', label: t('noItems'), disabled: true }];

  return (
    <MenuBar label={t('label')} title={nav.label('home')} testId="home-menu-bar">
      <Menu label={tc('file')} testId="home-menu-file" items={fileItems} />
      <Menu
        label={tc('edit')}
        testId="home-menu-edit"
        itemTestIdPrefix="home-menuitem-"
        items={[{
          id: 'desktop-wallpaper',
          label: t('wallpaper'),
          disabled: !canEditBackground,
          title: canEditBackground ? undefined : t('wallpaperAdminsOnly'),
          onSelect: onEditBackground,
        }, {
          id: 'edit-widgets',
          label: t('widgets'),
          disabled: !canEditBackground,
          title: canEditBackground ? undefined : t('widgetsAdminsOnly'),
          onSelect: onEditWidgets,
        }]}
      />
      <Menu label={tc('view')} testId="home-menu-view" items={viewItems} />
    </MenuBar>
  );
}
