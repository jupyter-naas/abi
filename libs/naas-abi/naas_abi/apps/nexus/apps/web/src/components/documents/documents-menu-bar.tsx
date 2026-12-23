'use client';

import type { ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useNavText } from '@/components/shell/nav-registry';
import { cn } from '@/lib/utils';
import { Menu, MenuBar, menuClasses, type MenuEntry } from '@/components/ui/menu';
import { useWithShellViewItems } from '@/components/shell/shell-view-menu';
import {
  DOCUMENT_PARAGRAPH_STYLES,
  type DocumentParagraphStyleId,
  type DocumentsInsertKind,
  useParagraphStyleLabel,
} from './documents-outline';

export type DocumentsEditorMode = 'preview' | 'code';

export function isDocumentsTypingTarget(target: EventTarget | null): boolean {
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
export type SectionsEditMenuLabels = {
  undo: string;
  redo: string;
  duplicate: string;
  delete: string;
  manualEdit: string;
};

export function buildSectionsEditMenu(opts: {
  labels: SectionsEditMenuLabels;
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
export type SectionsInsertMenuLabels = {
  pageBreak: string;
  heading: string;
  paragraph: string;
  duplicate: string;
};

export function buildSectionsInsertMenu(opts: {
  labels: SectionsInsertMenuLabels;
  canInsert: boolean;
  canDuplicate: boolean;
  onInsert: (kind: DocumentsInsertKind) => void;
  onDuplicate: () => void;
}): MenuEntry[] {
  return [
    {
      id: 'page-break',
      label: opts.labels.pageBreak,
      disabled: !opts.canInsert,
      onSelect: () => opts.onInsert('page-break'),
    },
    {
      id: 'heading',
      label: opts.labels.heading,
      disabled: !opts.canInsert,
      onSelect: () => opts.onInsert('heading'),
    },
    {
      id: 'paragraph',
      label: opts.labels.paragraph,
      disabled: !opts.canInsert,
      onSelect: () => opts.onInsert('paragraph'),
    },
    { id: 'sep-dup', kind: 'separator' },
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

export interface DocumentsMenuBarProps {
  /** File → New document */
  onNewPresentation: () => void;
  /** Block a second File → New while create is already in flight. */
  newDisabled?: boolean;
  /** File → Save (git commit under the hood). Omit on index/new pages. */
  onCommit?: () => void;
  commitDisabled?: boolean;
  /** File → Save to My Files (MinIO copy). Omit when not on an open document. */
  onSaveToMyDrive?: () => void;
  saveToMyDriveDisabled?: boolean;
  /** File → Export to PDF. Omit when not on an open document. */
  onExportPdf?: () => void;
  /** File → Export to PDF. Omit when not on an open document. */
  onExportPptx?: () => void;
  /** File → Export HTML. Omit when not on an open document. */
  onExportHtml?: () => void;
  exportDisabled?: boolean;
  /** Edit / Insert page-break and heading. Omit on index/new pages. */
  onInsert?: (kind: DocumentsInsertKind) => void;
  /** @deprecated leftover name; use onInsert */
  onInsertSection?: (kind: DocumentsInsertKind) => void;
  insertSectionDisabled?: boolean;
  onDuplicateSection?: () => void;
  duplicateSectionDisabled?: boolean;
  onDeleteSection?: () => void;
  deleteSectionDisabled?: boolean;
  /** View → Preview / Code / Refresh. Omit on index/new pages. */
  mode?: DocumentsEditorMode;
  onModeChange?: (mode: DocumentsEditorMode) => void;
  /** Edit → Manual edit. Off by default. Omit on index/new pages. */
  manualEdit?: boolean;
  onManualEditChange?: (enabled: boolean) => void;
  manualEditDisabled?: boolean;
  /** View → Refresh (reload document from Forgejo / server). */
  onRefresh?: () => void;
  refreshDisabled?: boolean;
  /** Optional trailing controls (save status). */
  trailing?: ReactNode;
  /** Style picker: Normal text, Title, Subtitle, Heading 1/2/3. No Options item. */
  paragraphStyle?: DocumentParagraphStyleId;
  onParagraphStyleChange?: (style: DocumentParagraphStyleId) => void;
  paragraphStyleDisabled?: boolean;
}

/**
 * Lean document menu bar: File, Edit, View, Insert. All four always
 * render. On pages with no open document yet (index/new) the Edit/View/Insert
 * items are just disabled rather than the menus disappearing, so the bar
 * looks the same on every Documents page.
 * Format / Arrange / Tools stay out of this pass. The style picker is the
 * paragraph-style dropdown (not an Options menu).
 */
export function DocumentsMenuBar({
  onNewPresentation,
  newDisabled,
  onCommit,
  commitDisabled,
  onSaveToMyDrive,
  saveToMyDriveDisabled,
  onExportPdf,
  onExportPptx,
  onExportHtml,
  exportDisabled,
  onInsert,
  onInsertSection,
  insertSectionDisabled,
  onDuplicateSection,
  duplicateSectionDisabled,
  onDeleteSection,
  deleteSectionDisabled,
  mode,
  onModeChange,
  manualEdit = false,
  onManualEditChange,
  manualEditDisabled,
  onRefresh,
  refreshDisabled,
  trailing,
  paragraphStyle = 'normal',
  onParagraphStyleChange,
  paragraphStyleDisabled,
}: DocumentsMenuBarProps) {
  const mod = modKey();
  const t = useTranslations('documents.menu');
  const tm = useTranslations('documents.office.menu');
  const tc = useTranslations('common');
  const nav = useNavText();
  const styleLabel = useParagraphStyleLabel();

  const fileItems: MenuEntry[] = [
    {
      id: 'new',
      label: t('newDocument'),
      disabled: newDisabled,
      onSelect: onNewPresentation,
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
  if (onExportPdf) {
    exportItems.push({
      id: 'export-pdf',
      label: tm('printPdf'),
      disabled: exportDisabled,
      onSelect: onExportPdf,
    });
  }
  if (!onExportPdf && onExportPptx) {
    exportItems.push({
      id: 'export-pdf',
      label: tm('printPdf'),
      disabled: exportDisabled,
      onSelect: onExportPptx,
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
  // document yet) just get that item disabled instead of the whole menu
  // vanishing, so the bar looks identical everywhere in Documents.
  const canToggleManualEdit = Boolean(onManualEditChange) && mode !== 'code';
  const editItems = buildSectionsEditMenu({
    labels: {
      undo: tc('undo'),
      redo: tm('redo'),
      duplicate: t('duplicatePage'),
      delete: t('deletePage'),
      manualEdit: tm('manualEdit'),
    },
    canDuplicate: Boolean(onDuplicateSection) && !duplicateSectionDisabled,
    canDelete: Boolean(onDeleteSection) && !deleteSectionDisabled,
    mod,
    onDuplicate: () => onDuplicateSection?.(),
    onDelete: () => onDeleteSection?.(),
    manualEdit,
    canManualEdit: canToggleManualEdit && !manualEditDisabled,
    onManualEditChange,
  });

  const insertHandler = onInsert || onInsertSection;
  const insertItems = buildSectionsInsertMenu({
    labels: { pageBreak: t('pageBreak'), heading: t('heading'), paragraph: t('paragraph'), duplicate: t('duplicatePage') },
    canInsert: Boolean(insertHandler) && !insertSectionDisabled,
    canDuplicate: Boolean(onDuplicateSection) && !duplicateSectionDisabled,
    onInsert: (kind) => insertHandler?.(kind),
    onDuplicate: () => onDuplicateSection?.(),
  });

  const canChangeMode = Boolean(mode && onModeChange);
  const viewItems: MenuEntry[] = [
    {
      id: 'preview',
      label: tc('preview'),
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
      title={nav.label('documents')}
      trailing={trailing}
      testId="documents-menu-bar"
      data-new-disabled={newDisabled ? 'true' : undefined}
    >
      {menus.map(([key, label, items]) => (
        <Menu key={key} label={label} items={items} testId={`sections-menu-${key}`} itemTestIdPrefix="sections-menuitem-" />
      ))}
      <Menu
        testId="documents-style-picker"
        disabled={paragraphStyleDisabled || !onParagraphStyleChange}
        trigger={
          <button type="button" aria-label={t('paragraphStyle')} className={cn(menuClasses.trigger, 'min-w-[7.5rem] justify-between')}>
            <span className="truncate">{styleLabel(DOCUMENT_PARAGRAPH_STYLES.find((item) => item.id === paragraphStyle)?.id ?? 'normal')}</span>
            <ChevronDown size={11} className="opacity-60" />
          </button>
        }
        items={DOCUMENT_PARAGRAPH_STYLES.map((item) => ({
          id: item.id,
          label: styleLabel(item.id),
          checked: item.id === paragraphStyle,
          testId: `documents-style-${item.id}`,
          onSelect: () => onParagraphStyleChange?.(item.id),
        }))}
      />
    </MenuBar>
  );
}
