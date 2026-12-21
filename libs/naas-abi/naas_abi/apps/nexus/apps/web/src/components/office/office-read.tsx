'use client';

import type { ReactNode } from 'react';
import { Link2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Header } from '@/components/shell/header';
import { useText, type Message } from '@/i18n/message';
import { copyPageLink, desktopOnlyMessage } from '@/components/shell/desktop-only-gate';
import type { OfficeKind } from './office-kinds';

/** What a phone says under a document, deck or workbook it can only read (D1, #2114). */
export function officeReadHint(noun: OfficeKind['noun']): Message {
  return desktopOnlyMessage(`this ${noun}`, 'edit');
}

/**
 * The end of an item read on a phone: where to edit it, and its link to open it there.
 * The desktop-only gate's empty state, words and action (`DesktopOnlyGate`).
 */
export function OfficeReadFooter({ noun }: { noun: OfficeKind['noun'] }) {
  const text = useText();
  return (
    <footer data-office-read-footer="">
      <EmptyState
        title={text(officeReadHint(noun))}
        action={
          <Button variant="secondary" onClick={copyPageLink}>
            <Link2 size={16} aria-hidden="true" />
            Copy link
          </Button>
        }
      />
    </footer>
  );
}

/**
 * A document, deck or workbook page on a phone (D1, #2114): its title, then `loader` while it
 * opens, then the item read only. No menu bar, status bar or agent pane: editing is a computer's.
 */
export function OfficeReadPage({
  title,
  loading,
  loader,
  error,
  children,
}: {
  title: string;
  loading: boolean;
  loader: ReactNode;
  error: string | null;
  children: ReactNode;
}) {
  return (
    <div className="flex h-full flex-col" data-office-read="">
      <Header title={title} />
      {loading ? (
        loader
      ) : (
        <>
          {error && (
            <Notice tone="error" className="border-x-0 border-t-0">
              {error}
            </Notice>
          )}
          <div className="relative min-h-0 flex-1">{children}</div>
        </>
      )}
    </div>
  );
}
