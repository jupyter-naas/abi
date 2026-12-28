'use client';

import type { ReactNode, TableHTMLAttributes, TdHTMLAttributes } from 'react';
import { cn } from '@/lib/utils';
import { useScrollEdges } from '@/hooks/use-scroll-edges';

/** A markdown (hast) node, as react-markdown hands it to a component. */
type HastNode = { type?: string; value?: string; children?: HastNode[] };

/** The plain text of a markdown node. */
export function hastText(node: HastNode | undefined): string {
  if (!node) return '';
  if (node.type === 'text') return node.value ?? '';
  return (node.children ?? []).map(hastText).join('');
}

/**
 * A cell that stays on one line: a number, an amount, a percentage or a date
 * (no letters), or any short text. Breaking these ("+13.7 / %", "Chang / e")
 * is what made a table unreadable on a phone; the table scrolls instead.
 */
export function isCompactCell(text: string): boolean {
  const value = text.trim();
  if (value.length <= 20) return true;
  return value.length <= 32 && !/\p{L}/u.test(value);
}

/**
 * A markdown table inside its scroll wrapper. The wrapper fades the side that
 * hides more columns, so a phone shows there is more to swipe. Cell styling
 * lives in globals.css under `.chat-message-body .chat-table-scroll`.
 */
export function ChatTable({
  children,
  node: _node,
  ...props
}: TableHTMLAttributes<HTMLTableElement> & { children?: ReactNode; node?: unknown }) {
  const { ref, fadeProps } = useScrollEdges<HTMLDivElement>();
  return (
    <div ref={ref} className="chat-table-scroll scroll-fade" {...fadeProps}>
      <table {...props}>{children}</table>
    </div>
  );
}

/** A body cell: compact cells keep to one line. */
export function ChatTableCell({
  children,
  className,
  node,
  ...props
}: TdHTMLAttributes<HTMLTableCellElement> & { children?: ReactNode; node?: HastNode }) {
  return (
    <td {...props} className={cn(className, isCompactCell(hastText(node)) && 'is-compact')}>
      {children}
    </td>
  );
}
