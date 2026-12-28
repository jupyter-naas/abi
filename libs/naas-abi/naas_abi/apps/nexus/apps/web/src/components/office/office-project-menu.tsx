'use client';

import { Archive, ArchiveRestore, Edit2, MoreVertical } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { cn } from '@/lib/utils';
import type { OfficeKind } from './office-kinds';

/**
 * Same overflow as a chat conversation row: Rename, Archive. Pin/Delete stay off;
 * documents, workbooks and decks are git projects, not chat threads.
 *
 * Opens on the ⋯ button and, controlled through `open`, on a right-click of the row or
 * card that owns it. The kit menu portals and flips, so a gallery card's
 * `overflow-hidden` or the status footer never clips it.
 */
/** The menu's words, translated by the caller: Rename, Archive, Restore. */
export type OfficeProjectMenuLabels = { rename: string; archive: string; restore: string };

export function officeProjectMenuItems({
  onRename,
  onArchive,
  archived = false,
  labels,
}: {
  onRename: () => void;
  onArchive: () => void;
  /** An archived project: the toggle reads Restore. */
  archived?: boolean;
  labels: OfficeProjectMenuLabels;
}): MenuEntry[] {
  return [
    { id: 'rename', label: labels.rename, icon: <Edit2 size={12} />, onSelect: onRename },
    archived
      ? { id: 'archive', label: labels.restore, icon: <ArchiveRestore size={12} />, onSelect: onArchive }
      : { id: 'archive', label: labels.archive, icon: <Archive size={12} />, onSelect: onArchive },
  ];
}

/** The menu's words in the page's language. */
export function useOfficeProjectMenuLabels(): OfficeProjectMenuLabels {
  const t = useTranslations('documents.office.menu');
  const tc = useTranslations('common');
  return { rename: tc('rename'), archive: tc('archive'), restore: tc('restore') };
}

export function OfficeProjectMenu({
  kind,
  open,
  onOpenChange,
  onRename,
  onArchive,
  archived = false,
  triggerClassName,
}: {
  kind: Pick<OfficeKind, 'id'>;
  archived?: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRename: () => void;
  onArchive: () => void;
  triggerClassName?: string;
}) {
  const labels = useOfficeProjectMenuLabels();
  const tc = useTranslations('common');
  return (
    <div className="flex shrink-0" data-testid={`${kind.id}-project-menu`}>
      <Menu
        open={open}
        onOpenChange={onOpenChange}
        align="end"
        contentTestId={`${kind.id}-project-menu-panel`}
        items={officeProjectMenuItems({ onRename, onArchive, archived, labels })}
        trigger={
          <Button
            variant="ghost"
            size="icon"
            aria-label={tc('moreActions')}
            className={cn('h-5 w-5 rounded', triggerClassName)}
            onClick={(event) => {
              // The ⋯ sits beside a link: never let the click reach it.
              event.preventDefault();
              event.stopPropagation();
            }}
          >
            <MoreVertical size={12} />
          </Button>
        }
      />
    </div>
  );
}
