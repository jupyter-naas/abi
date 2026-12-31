'use client';

/**
 * The database view bar's Search: a field on a wide screen; on a phone, an icon that opens
 * the field. A filled query keeps the field open so the text stays visible. `onExpandedChange`
 * says when a phone shows the field, so the bar can give it the room of the tabs.
 */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Search } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { ToolbarButton } from './primitives';

export function ViewBarSearch({
  value,
  onChange,
  placeholder,
  ariaLabel,
  inputClassName,
  className,
  children,
  onExpandedChange,
  compact = false,
  focusKey = 0,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  ariaLabel?: string;
  inputClassName?: string;
  className?: string;
  /** Drawn under the open field (Graph Explore's hits). */
  children?: ReactNode;
  /** True while a phone (or a `compact` bar) shows the field instead of the icon. */
  onExpandedChange?: (expanded: boolean) => void;
  /** An icon that opens the field on any screen, as on a phone (a bar beside an open detail). */
  compact?: boolean;
  /** The field takes the focus each time this grows (a page's "/" key). */
  focusKey?: number;
}) {
  const tc = useTranslations('common');
  const isMobile = useIsMobile();
  const shown = placeholder ?? tc('search');
  const [open, setOpen] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const folds = isMobile || compact;
  const showField = !folds || open || value.length > 0;
  const name = ariaLabel ?? shown;
  const expanded = folds && showField;

  useEffect(() => {
    onExpandedChange?.(expanded);
  }, [expanded, onExpandedChange]);

  useEffect(() => {
    if (open && showField) input.current?.focus();
  }, [open, showField]);

  const lastFocus = useRef(focusKey);
  useEffect(() => {
    if (focusKey === lastFocus.current) return;
    lastFocus.current = focusKey;
    setOpen(true);
    input.current?.focus();
  }, [focusKey]);

  if (!showField) {
    return (
      <ToolbarButton title={name} aria-label={name} onClick={() => setOpen(true)}>
        <Search size={13} aria-hidden />
      </ToolbarButton>
    );
  }

  return (
    <div className={cn('relative', className)}>
      <Search size={13} className="absolute start-2 top-1/2 -translate-y-1/2 text-muted-foreground" aria-hidden />
      <input
        ref={input}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onBlur={(event) => {
          if (!value && !event.currentTarget.parentElement?.contains(event.relatedTarget as Node)) setOpen(false);
        }}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && value) {
            event.preventDefault();
            onChange('');
          } else if (event.key === 'Escape') {
            setOpen(false);
            input.current?.blur();
          }
        }}
        placeholder={shown}
        aria-label={name}
        className={cn('h-8 border bg-background ps-7 pe-2 text-xs focus:outline-none', inputClassName)}
      />
      {children}
    </div>
  );
}
