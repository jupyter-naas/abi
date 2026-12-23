'use client';

import type { ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { Menu, MenuBar, type MenuEntry } from '@/components/ui/menu';
import { useWithShellViewItems } from '@/components/shell/shell-view-menu';
import { useNavText } from '@/components/shell/nav-registry';

export type SheetsEditorMode = 'preview' | 'code';

export function isSheetsTypingTarget(target: EventTarget | null): boolean {
  if (target == null || typeof target !== 'object') return false;
  const el = target as {
    tagName?: string;
    isContentEditable?: boolean;
    closest?: (selector: string) => unknown;
  };
  const tag = (el.tagName || '').toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (el.isContentEditable) return true;
  if (typeof el.closest === 'function') {
    return Boolean(
      el.closest('input, textarea, select, [contenteditable="true"], .monaco-editor'),
    );
  }
  return false;
}

/** The Edit menu's words, translated by the caller. */
export type SheetsEditMenuLabels = {
  undo: string;
  redo: string;
  duplicate: string;
  delete: string;
  manualEdit: string;
};

export function buildSheetsEditMenu(opts: {
  labels: SheetsEditMenuLabels;
  canDuplicate: boolean;
  canDelete: boolean;
  mod: string;
  onDuplicate: () => void;
  onDelete: () => void;
  manualEdit?: boolean;
  canManualEdit?: boolean;
  onManualEditChange?: (enabled: boolean) => void;
}): MenuEntry[] {
  return [
    { id: 'undo', label: opts.labels.undo, shortcut: `${opts.mod}Z`, disabled: true },
    { id: 'redo', label: opts.labels.redo, shortcut: `${opts.mod}Y`, disabled: true },
    { id: 'sep-history', kind: 'separator' },
    {
      id: 'duplicate',
      label: opts.labels.duplicate,
      disabled: !opts.canDuplicate,
      onSelect: opts.onDuplicate,
    },
    {
      id: 'delete',
      label: opts.labels.delete,
      shortcut: 'Del',
      disabled: !opts.canDelete,
      onSelect: opts.onDelete,
    },
    { id: 'sep-manual-edit', kind: 'separator' },
    {
      id: 'manual-edit',
      label: opts.labels.manualEdit,
      disabled: !opts.canManualEdit,
      checked: Boolean(opts.manualEdit),
      onSelect: () => opts.onManualEditChange?.(!opts.manualEdit),
    },
  ];
}

/** The Insert menu's words, translated by the caller. */
export type SheetsInsertMenuLabels = { newTab: string; duplicate: string };

export function buildSheetsInsertMenu(opts: {
  labels: SheetsInsertMenuLabels;
  canInsert: boolean;
  canDuplicate: boolean;
  onInsertTab: () => void;
  onDuplicate: () => void;
}): MenuEntry[] {
  return [
    {
      id: 'new-tab',
      label: opts.labels.newTab,
      disabled: !opts.canInsert,
      onSelect: opts.onInsertTab,
    },
    {
      id: 'duplicate',
      label: opts.labels.duplicate,
      disabled: !opts.canDuplicate,
      onSelect: opts.onDuplicate,
    },
  ];
}

function modKey(): string {
  if (typeof navigator !== 'undefined' && /Mac|iPhone|iPad/i.test(navigator.platform)) {
    return '⌘';
  }
  return 'Ctrl+';
}

export interface SheetsMenuBarProps {
  /** File → New Workbook */
  onNewWorkbook: () => void;
  /** File → Save (git commit under the hood). Omit on index/new pages. */
  onCommit?: () => void;
  commitDisabled?: boolean;
  /** File → Save to My Files (MinIO copy). Omit when not on an open workbook. */
  onSaveToMyDrive?: () => void;
  saveToMyDriveDisabled?: boolean;
  /** File → Export to XLSX (server-side; formula strings preserved). */
  onExportXlsx?: () => void;
  /** File → Export HTML. Omit when not on an open workbook. */
  onExportHtml?: () => void;
  exportDisabled?: boolean;
  /** Edit / Insert tab actions. Omit on index/new pages. */
  onInsertTab?: () => void;
  insertTabDisabled?: boolean;
  onDuplicateTab?: () => void;
  duplicateTabDisabled?: boolean;
  onDeleteTab?: () => void;
  deleteTabDisabled?: boolean;
  /** View → Preview / Code / Refresh. Omit on index/new pages. */
  mode?: SheetsEditorMode;
  onModeChange?: (mode: SheetsEditorMode) => void;
  /** Edit → Manual edit. Off by default. Omit on index/new pages. */
  manualEdit?: boolean;
  onManualEditChange?: (enabled: boolean) => void;
  manualEditDisabled?: boolean;
  /** View → Refresh (reload workbook from Forgejo / server). */
  onRefresh?: () => void;
  refreshDisabled?: boolean;
  /** Optional trailing controls (save status). */
  trailing?: ReactNode;
}

/**
 * Spreadsheet-style menu bar: File, Edit, View, Insert. All four always
 * render. On pages with no open workbook yet (index/new) the Edit/View/Insert
 * items are just disabled rather than the menus disappearing, so the bar
 * looks the same on every Sheets page.
 */
export function SheetsMenuBar({
  onNewWorkbook,
  onCommit,
  commitDisabled,
  onSaveToMyDrive,
  saveToMyDriveDisabled,
  onExportXlsx,
  onExportHtml,
  exportDisabled,
  onInsertTab,
  insertTabDisabled,
  onDuplicateTab,
  duplicateTabDisabled,
  onDeleteTab,
  deleteTabDisabled,
  mode,
  onModeChange,
  manualEdit = false,
  onManualEditChange,
  manualEditDisabled,
  onRefresh,
  refreshDisabled,
  trailing,
}: SheetsMenuBarProps) {
  const mod = modKey();
  const t = useTranslations('sheets.menu');
  const tm = useTranslations('documents.office.menu');
  const tc = useTranslations('common');
  const nav = useNavText();

  const fileItems: MenuEntry[] = [
    {
      id: 'new',
      label: t('newWorkbook'),
      onSelect: onNewWorkbook,
    },
  ];
  const saveItems: MenuEntry[] = [];
  if (onCommit) {
    saveItems.push({
      id: 'commit',
      label: tc('save'),
      shortcut: `${mod}S`,
      disabled: commitDisabled,
      onSelect: onCommit,
    });
  }
  if (onSaveToMyDrive) {
    saveItems.push({
      id: 'save-to-my-drive',
      label: tm('saveToMyFiles'),
      disabled: saveToMyDriveDisabled,
      onSelect: onSaveToMyDrive,
    });
  }
  const exportItems: MenuEntry[] = [];
  if (onExportXlsx) {
    exportItems.push({
      id: 'export-xlsx',
      label: t('exportXlsx'),
      disabled: exportDisabled,
      onSelect: onExportXlsx,
    });
  }
  if (onExportHtml) {
    exportItems.push({
      id: 'export-html',
      label: tm('exportHtml'),
      disabled: exportDisabled,
      onSelect: onExportHtml,
    });
  }
  if (saveItems.length) {
    fileItems.push({ id: 'sep-save', kind: 'separator' }, ...saveItems);
  }
  if (exportItems.length) {
    fileItems.push({ id: 'sep-export', kind: 'separator' }, ...exportItems);
  }

  // File/Edit/View/Insert are always present, like a real app menu bar :
  // pages that haven't wired a given action (index/new pages have no open
  // workbook yet) just get that item disabled instead of the whole menu
  // vanishing, so the bar looks identical everywhere in Sheets.
  const canToggleManualEdit = Boolean(onManualEditChange) && mode !== 'code';
  const editItems = buildSheetsEditMenu({
    labels: {
      undo: tc('undo'),
      redo: tm('redo'),
      duplicate: t('duplicateTab'),
      delete: t('deleteTab'),
      manualEdit: tm('manualEdit'),
    },
    canDuplicate: Boolean(onDuplicateTab) && !duplicateTabDisabled,
    canDelete: Boolean(onDeleteTab) && !deleteTabDisabled,
    mod,
    onDuplicate: () => onDuplicateTab?.(),
    onDelete: () => onDeleteTab?.(),
    manualEdit,
    canManualEdit: canToggleManualEdit && !manualEditDisabled,
    onManualEditChange,
  }).filter(item => Boolean(onManualEditChange) || !['manual-edit', 'sep-manual-edit'].includes(item.id));

  const insertItems = buildSheetsInsertMenu({
    labels: { newTab: t('newTab'), duplicate: t('duplicateTab') },
    canInsert: Boolean(onInsertTab) && !insertTabDisabled,
    canDuplicate: Boolean(onDuplicateTab) && !duplicateTabDisabled,
    onInsertTab: () => onInsertTab?.(),
    onDuplicate: () => onDuplicateTab?.(),
  });

  const canChangeMode = Boolean(mode && onModeChange);
  const viewItems: MenuEntry[] = [
    {
      id: 'preview',
      label: t('spreadsheet'),
      disabled: !canChangeMode,
      checked: mode === 'preview',
      onSelect: () => onModeChange?.('preview'),
    },
    {
      id: 'code',
      label: tc('code'),
      disabled: !canChangeMode,
      checked: mode === 'code',
      onSelect: () => onModeChange?.('code'),
    },
    { id: 'sep-refresh', kind: 'separator' },
    {
      id: 'refresh',
      label: tc('refresh'),
      shortcut: `${mod}R`,
      disabled: !onRefresh || refreshDisabled,
      onSelect: () => onRefresh?.(),
    },
  ];
  const viewMenu = useWithShellViewItems(viewItems);

  const menus: [string, string, MenuEntry[]][] = [
    ['file', tc('file'), fileItems],
    ['edit', tm('edit'), editItems],
    ['view', tm('view'), viewMenu],
    ['insert', tm('insert'), insertItems],
  ];

  return (
    <MenuBar
      label={t('menus')}
      title={nav.label('sheets')}
      trailing={trailing}
      testId="sheets-menu-bar"
    >
      {menus.map(([key, label, items]) => (
        <Menu key={key} label={label} items={items} testId={`sheets-menu-${key}`} itemTestIdPrefix="sheets-menuitem-" />
      ))}
    </MenuBar>
  );
}
