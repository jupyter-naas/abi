'use client';

import { Link2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { copyPageLink } from '@/components/shell/desktop-only-gate';
import type { OfficeKind } from './office-kinds';

/** What a phone says under a document, deck or workbook it can only read (D1, #2114). */
export function officeReadHint(noun: OfficeKind['noun']): string {
  return `Open Nexus on a larger screen to edit this ${noun}`;
}

/**
 * The end of an item read on a phone: where to edit it, and its link to open it there.
 * The words and the action are the desktop-only gate's (`DesktopOnlyGate`).
 */
export function OfficeReadFooter({ noun }: { noun: OfficeKind['noun'] }) {
  return (
    <footer className="flex flex-col items-center gap-3 px-6 py-10 text-center" data-office-read-footer="">
      <p className="text-sm text-muted-foreground">{officeReadHint(noun)}</p>
      <Button variant="secondary" onClick={copyPageLink}>
        <Link2 size={16} aria-hidden="true" />
        Copy link
      </Button>
    </footer>
  );
}
