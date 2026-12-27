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
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  ariaLabel?: string;
  inputClassName?: string;
  className?: string;
  /** Drawn under the open field (Graph Explore's hits). */
  children?: ReactNode;
  /** True while a phone shows the field instead of the icon. */
  onExpandedChange?: (expanded: boolean) => void;
}) {
  const tc = useTranslations('common');
  const isMobile = useIsMobile();
  const shown = placeholder ?? tc('search');
  const [open, setOpen] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const showField = !isMobile || open || value.length > 0;
  const name = ariaLabel ?? shown;
  const expanded = isMobile && showField;

  useEffect(() => {
    onExpandedChange?.(expanded);
  }, [expanded, onExpandedChange]);

  useEffect(() => {
    if (open && showField) input.current?.focus();
  }, [open, showField]);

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
          if (event.key === 'Escape' && !value) {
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
