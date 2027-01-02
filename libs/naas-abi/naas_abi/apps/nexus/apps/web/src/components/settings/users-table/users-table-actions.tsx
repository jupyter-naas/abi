'use client';

import { useRef } from 'react';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { useTranslations } from 'next-intl';
import { ChevronDown, Download, RefreshCw } from 'lucide-react';
import type { UsersExportFormat } from './users-table-export';

/**
 * Users › Reload, at an organization or the platform (a workspace's header has the settings
 * Reload): read the table again.
 */
export function UsersReloadButton({ onReload, busy = false }: { onReload: () => void; busy?: boolean }) {
  const tc = useTranslations('common');
  return (
    <button
      type="button"
      className="org-settings-users-secondary-button"
      onClick={onReload}
      disabled={busy}
      title={tc('reload')}
      aria-label={tc('reload')}
      data-action="reload"
    >
      <RefreshCw size={16} className={busy ? 'animate-spin' : undefined} />
    </button>
  );
}

/** What Export offers, in its menu and in a header's ⋯ menu once it folds. */
export const USERS_EXPORT_FORMATS: { format: UsersExportFormat; label: string }[] = [
  { format: 'csv', label: 'CSV' },
  { format: 'xlsx', label: 'Excel (.xlsx)' },
];

/** Users › Export: the rows the table shows (search and filters applied), as CSV or Excel. */
export function UsersExportMenu({
  onExport,
  disabled = false,
  title,
  iconOnly = false,
  connect,
}: {
  onExport: (format: UsersExportFormat) => void;
  /** Nothing to export; the menu still opens when there is something to `connect`. */
  disabled?: boolean;
  /** A last entry that is no file: the table read live from another tool. */
  connect?: { label: string; note: string; onSelect: () => void };
  /** A toolbar icon (a database view's bar), not a labelled button. */
  iconOnly?: boolean;
  /** Why it is disabled, when it is. */
  title?: string;
}) {
  const tc = useTranslations('common');
  const connecting = useRef(false);
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        {iconOnly ? (
          <button
            type="button"
            className="flex h-8 items-center px-2 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
            data-action="export"
            disabled={disabled && !connect}
            title={title ?? tc('export')}
            aria-label={tc('export')}
          >
            <Download size={14} aria-hidden />
          </button>
        ) : (
          <button
            type="button"
            className="org-settings-users-secondary-button"
            data-action="export"
            disabled={disabled && !connect}
            title={title}
          >
            <Download size={16} />
            {tc('export')}
            <ChevronDown size={14} />
          </button>
        )}
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="end"
          sideOffset={4}
          className="org-settings-users-export-menu"
          onCloseAutoFocus={() => {
            // Once the menu has closed: it gives focus back to Export, which would take it out of a
            // dialog opened sooner.
            if (connecting.current) connect?.onSelect();
            connecting.current = false;
          }}
        >
          {USERS_EXPORT_FORMATS.map(({ format, label }) => (
            <DropdownMenu.Item
              key={format}
              className="org-settings-users-export-item"
              disabled={disabled}
              onSelect={() => onExport(format)}
            >
              {label}
            </DropdownMenu.Item>
          ))}
          {connect ? (
            <DropdownMenu.Item
              className="org-settings-users-export-item org-settings-users-export-connect"
              data-action="connect"
              onSelect={() => {
                connecting.current = true;
              }}
            >
              {connect.label}
              <span className="org-settings-users-export-note">{connect.note}</span>
            </DropdownMenu.Item>
          ) : null}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
