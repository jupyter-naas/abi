'use client';

import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { ChevronDown } from 'lucide-react';
import { isRtlElement } from '@/i18n/bidi';
import { cn } from '@/lib/utils';
import { isBoundedType, type PropertyType } from './model';

// ---------------------------------------------------------------------------
// Property rendering
// ---------------------------------------------------------------------------

/** A property value as Notion renders it: tags for selects, plain text otherwise. */
export function PropertyTags({
  values,
  type,
  tagClass,
  className,
}: {
  values: string[];
  type: PropertyType;
  /** Tag colors per value; neutral when omitted. */
  tagClass?: (value: string) => string;
  className?: string;
}) {
  if (values.length === 0) {
    return <span className={cn('text-xs text-muted-foreground/50', className)}>—</span>;
  }

  if (isBoundedType(type)) {
    return (
      <span className={cn('flex flex-wrap items-center gap-1', className)}>
        {values.map((value) => (
          <span
            key={value}
            className={cn(
              'inline-block px-1.5 py-0.5 text-caption font-medium',
              tagClass?.(value) ?? 'bg-muted text-muted-foreground',
            )}
          >
            {value}
          </span>
        ))}
      </span>
    );
  }

  return (
    <span className={cn('text-xs text-muted-foreground', type === 'url' && 'font-mono', className)}>
      {values.join(', ')}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Popover — toolbar menus (filter, sort, group, properties, view options)
// ---------------------------------------------------------------------------

export function Popover({
  trigger,
  children,
  align = 'start',
  width = 'w-72',
  className,
  portal = false,
}: {
  trigger: (props: { open: boolean; toggle: () => void }) => ReactNode;
  children: ReactNode | ((close: () => void) => ReactNode);
  /** The side of the trigger the panel lines up with: its start or its end, which follow the direction. */
  align?: 'start' | 'end';
  width?: string;
  className?: string;
  /**
   * Render the panel over the page (fixed, in document.body) instead of under the
   * trigger: for triggers inside a scrolling strip (the view tabs), whose overflow
   * would otherwise clip the panel and scroll it inside the bar.
   */
  portal?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState<CSSProperties | null>(null);

  // Portal mode: place the panel under the trigger, inside the viewport, and follow
  // it on scroll and resize.
  useLayoutEffect(() => {
    if (!open || !portal) {
      setPosition(null);
      return;
    }
    const place = () => {
      const rect = ref.current?.getBoundingClientRect();
      if (!rect) return;
      const margin = 8;
      const panelWidth = panelRef.current?.offsetWidth ?? 0;
      // Screen coordinates: the trigger's end is its left edge right to left.
      const atRight = (align === 'end') !== isRtlElement(ref.current);
      const preferred = atRight ? rect.right - panelWidth : rect.left;
      const left = Math.max(margin, Math.min(preferred, window.innerWidth - panelWidth - margin));
      setPosition({ position: 'fixed', top: rect.bottom + 4, left });
    };
    place();
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => {
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
    };
  }, [open, portal, align]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (ref.current?.contains(target) || panelRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const close = () => setOpen(false);
  const content = typeof children === 'function' ? children(close) : children;

  return (
    <div ref={ref} className={cn('relative', className)}>
      {trigger({ open, toggle: () => setOpen((v) => !v) })}
      {open && !portal && (
        <div
          className={cn(
            'absolute z-50 mt-1 max-h-[70vh] overflow-y-auto border border-border bg-popover p-2 shadow-lg',
            width,
            align === 'end' ? 'end-0' : 'start-0',
          )}
        >
          {content}
        </div>
      )}
      {open && portal && typeof document !== 'undefined' &&
        createPortal(
          <div
            ref={panelRef}
            style={position ?? { position: 'fixed', top: 0, left: 0, visibility: 'hidden' }}
            className={cn(
              'z-50 max-h-[70vh] max-w-[calc(100vw-16px)] overflow-y-auto border border-border bg-popover p-2 shadow-lg',
              width,
            )}
          >
            {content}
          </div>,
          document.body,
        )}
    </div>
  );
}

/** Toolbar button styling shared by every popover trigger. */
export function ToolbarButton({
  active,
  children,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { active?: boolean }) {
  return (
    <button
      type="button"
      {...props}
      className={cn(
        'flex h-8 items-center gap-1.5 px-2 text-xs font-medium transition-colors',
        active
          ? 'bg-workspace-accent/10 text-workspace-accent'
          : 'text-muted-foreground hover:bg-muted hover:text-foreground',
        props.className,
      )}
    >
      {children}
    </button>
  );
}

/** A `<select>` styled like the rest of the toolbar menus. */
export function MenuSelect({
  value,
  onChange,
  children,
  className,
}: {
  value: string;
  onChange: (value: string) => void;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('relative', className)}>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="h-7 w-full appearance-none border bg-background ps-2 pe-6 text-xs focus:outline-none focus:ring-1 focus:ring-workspace-accent/40"
      >
        {children}
      </select>
      <ChevronDown
        size={11}
        className="pointer-events-none absolute end-1.5 top-1/2 -translate-y-1/2 text-muted-foreground"
      />
    </div>
  );
}
