'use client';

import { useState, type HTMLAttributes, type ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';
import { cn } from '@/lib/utils';

/**
 * One line that opens: what happened, or what is set, in a sentence, and the whole of it on a click.
 * It keeps its own state, unless the owner gives `open` (to open the line that holds a refused field).
 */
export function Fold({
  summary,
  children,
  defaultOpen = false,
  open: givenOpen,
  onOpenChange,
  className,
  ...rest
}: Omit<HTMLAttributes<HTMLDivElement>, 'children'> & {
  summary: ReactNode;
  children: ReactNode;
  defaultOpen?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const [ownOpen, setOwnOpen] = useState(defaultOpen);
  const open = givenOpen ?? ownOpen;
  const toggle = () => {
    setOwnOpen(!open);
    onOpenChange?.(!open);
  };
  return (
    <div
      {...rest}
      // In a card (`on-tint`), a fold has the card's own colour and no line beside it.
      className={cn(
        'min-w-0 text-[length:var(--font-size-sm)] text-[color:var(--muted-foreground-hex)] [.on-tint_&]:text-[color:color-mix(in_srgb,var(--foreground-hex)_75%,transparent)]',
        className,
      )}
    >
      <button
        type="button"
        // On a phone, the place for a finger is over the start of what is open below.
        className="touch-target flex max-w-full items-start gap-[9px] text-start leading-[1.55] hover:text-[color:var(--foreground-hex)] max-md:z-[1]"
        aria-expanded={open}
        onClick={toggle}
      >
        <ChevronRight
          size={14}
          aria-hidden="true"
          className={cn('mt-1 shrink-0 transition-transform duration-150 ease-[ease]', open ? 'rotate-90' : 'rtl:-scale-x-100')}
        />
        <span className="min-w-0 [overflow-wrap:anywhere]">{summary}</span>
      </button>
      {open && (
        <div className="ms-[7px] mt-2 grid gap-2 border-s border-[color:var(--border-hex)] ps-[15px] [.on-tint_&]:ms-0 [.on-tint_&]:border-0 [.on-tint_&]:ps-0">
          {children}
        </div>
      )}
    </div>
  );
}
