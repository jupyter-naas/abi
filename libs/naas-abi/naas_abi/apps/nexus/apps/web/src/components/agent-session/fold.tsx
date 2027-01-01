'use client';

/** One line that opens: what happened in a sentence, and the whole of it on a click. */
import { useState, type HTMLAttributes, type ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';

export function Fold({ summary, children, defaultOpen = false, ...rest }: Omit<HTMLAttributes<HTMLDivElement>, 'children'> & { summary: ReactNode; children: ReactNode; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div {...rest} className="agent-session-fold">
      <button type="button" className="agent-session-fold-head touch-target" aria-expanded={open} onClick={() => setOpen((was) => !was)}>
        <ChevronRight size={14} aria-hidden="true" className="agent-session-chevron" data-open={open ? '' : undefined} />
        <span className="agent-session-fold-words">{summary}</span>
      </button>
      {open && <div className="agent-session-fold-body">{children}</div>}
    </div>
  );
}
