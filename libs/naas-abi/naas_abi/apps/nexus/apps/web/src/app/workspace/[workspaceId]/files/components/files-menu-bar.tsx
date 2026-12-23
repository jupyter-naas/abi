'use client';

import {
  ONTOLOGY_SPACING,
  type OntologySpacingValue,
} from '@/lib/ontology-spacing';
import { useTranslations } from 'next-intl';
import { Menu, MenuBar, type MenuEntry } from '@/components/ui/menu';
import { useWithShellViewItems } from '@/components/shell/shell-view-menu';
import { useNavText } from '@/components/shell/nav-registry';

export type FilesViewMode = 'list' | 'grid';


export type FilesMenuBarProps = {
  /** All Views is open: its folders are the views, nothing can be created or uploaded there. */
  isViewsRoot: boolean;
  loading: boolean;
  viewMode: FilesViewMode;
  onViewModeChange: (mode: FilesViewMode) => void;
  /** Same Compact / Comfortable / Spacious labels as Ontology View → Spacing. */
  spacing: OntologySpacingValue;
  onSpacingChange: (value: OntologySpacingValue) => void;
  onNewFile: () => void;
  onNewFolder: () => void;
  onUpload: () => void;
  onRefresh: () => void;
  onOpenDriveSettings: () => void;
  /** File › My downloads…: the folder archives prepared for the person (not in a view). */
  onOpenMyDownloads?: () => void;
  showMyDownloads?: boolean;
  /** "Drive settings…" is shown only to who may open Platform settings › Drives. */
  showDriveSettings: boolean;
  /** The open folder is a system folder: nothing can be created or uploaded in it. */
  isSystemFolder: boolean;
  /** Names starting with "." — hidden unless on, and read-only either way. */
  showSystemFiles: boolean;
  onShowSystemFilesChange: (show: boolean) => void;
};

/**
 * App menu for Files. Mounted via `<Header nav=…>` into the shell TopNav
 * app-menu slot, same pattern as Ontology / Knowledge Graph / Slides.
 */
export function FilesMenuBar({
  isViewsRoot,
  loading,
  viewMode,
  onViewModeChange,
  spacing,
  onSpacingChange,
  onNewFile,
  onNewFolder,
  onUpload,
  onRefresh,
  onOpenDriveSettings,
  onOpenMyDownloads,
  showMyDownloads = false,
  showDriveSettings,
  isSystemFolder,
  showSystemFiles,
  onShowSystemFilesChange,
}: FilesMenuBarProps) {
  const t = useTranslations('files.menu');
  const tc = useTranslations('common');
  const nav = useNavText();
  // The spacings' names (`ONTOLOGY_SPACING` holds ids since #2151): `files.menu.spacingOptions.<id>`.
  const spacingLabel = (value: OntologySpacingValue) => t(`spacingOptions.${value}`);
  const locked = isViewsRoot || isSystemFolder;
  const fileItems: MenuEntry[] = [
    { id: 'new-file', label: t('newFile'), disabled: locked, onSelect: onNewFile },
    { id: 'new-folder', label: t('newFolder'), disabled: locked, onSelect: onNewFolder },
    { id: 'sep-upload', kind: 'separator' },
    { id: 'upload', label: t('upload'), disabled: locked, onSelect: onUpload },
    { id: 'sep-refresh', kind: 'separator' },
    { id: 'refresh', label: loading ? tc('refreshing') : tc('refresh'), disabled: loading, onSelect: onRefresh },
    ...(showMyDownloads && onOpenMyDownloads
      ? ([
          { id: 'sep-downloads', kind: 'separator' },
          { id: 'my-downloads', label: t('myDownloads'), onSelect: onOpenMyDownloads },
        ] satisfies MenuEntry[])
      : []),
    ...(showDriveSettings
      ? ([
          { id: 'sep-drive', kind: 'separator' },
          { id: 'drive-settings', label: t('driveSettings'), onSelect: onOpenDriveSettings },
        ] satisfies MenuEntry[])
      : []),
  ];
  const viewItems: MenuEntry[] = [
    { id: 'layout', kind: 'heading', label: tc('layout') },
    { id: 'list', label: tc('list'), checked: viewMode === 'list', onSelect: () => onViewModeChange('list') },
    { id: 'grid', label: t('grid'), checked: viewMode === 'grid', onSelect: () => onViewModeChange('grid') },
    { id: 'sep-spacing', kind: 'separator' },
    {
      id: 'spacing',
      kind: 'submenu',
      label: tc('spacing'),
      value: spacingLabel(ONTOLOGY_SPACING.some((option) => option.value === spacing) ? spacing : 'compact'),
      items: ONTOLOGY_SPACING.map((option) => ({
        id: `spacing-${option.value}`,
        label: spacingLabel(option.value),
        checked: option.value === spacing,
        onSelect: () => onSpacingChange(option.value),
      })),
    },
    { id: 'sep-system', kind: 'separator' },
    {
      id: 'show-system-files',
      label: t('showSystemFiles'),
      checked: showSystemFiles,
      title: t('showSystemFilesHint'),
      onSelect: () => onShowSystemFilesChange(!showSystemFiles),
    },
  ];
  const viewMenu = useWithShellViewItems(viewItems);

  return (
    <MenuBar label={t('menus')} title={nav.label('files')} testId="files-menu-bar">
      <Menu label={tc('file')} testId="files-menu-file" itemTestIdPrefix="files-menuitem-" items={fileItems} />
      <Menu label={t('view')} testId="files-menu-view" itemTestIdPrefix="files-menuitem-" items={viewMenu} />
    </MenuBar>
  );
}
