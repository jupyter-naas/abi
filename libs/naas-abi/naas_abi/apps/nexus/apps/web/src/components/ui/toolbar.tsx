'use client';

import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { MoreHorizontal } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button, type ButtonProps } from './button';
import { Menu, type MenuEntry } from './menu';

/**
 * The bar above a pane's content: search and filters on the left, actions on the right.
 * Put the items that belong together in a `ToolbarGroup`, and a `ToolbarSeparator`
 * between groups. Use `Button size="icon"` (or `sm`) for its buttons. Controls that may not
 * fit a narrow pane go in a `ToolbarItems`, which folds them into a ⋯ menu.
 */
export function Toolbar({
  children,
  end,
  label,
  className,
}: {
  children?: ReactNode;
  /** Pushed to the right edge (the pane's actions). */
  end?: ReactNode;
  /** Accessible name, e.g. "Files toolbar". */
  label: string;
  className?: string;
}) {
  return (
    <div
      role="toolbar"
      aria-label={label}
      className={cn('flex min-h-10 min-w-0 items-center gap-2 border-b border-border px-3 py-1.5', className)}
    >
      {children}
      {end ? <div className="ml-auto flex shrink-0 items-center gap-1">{end}</div> : null}
    </div>
  );
}

export function ToolbarGroup({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn('flex min-w-0 items-center gap-1', className)}>{children}</div>;
}

export function ToolbarSeparator() {
  return <span role="separator" aria-orientation="vertical" className="mx-1 h-5 w-px shrink-0 bg-border" />;
}

/** One control of a `ToolbarItems` row. */
export interface ToolbarItem {
  id: string;
  /** The control in the row. */
  node: ReactNode;
  /** Its rows in the ⋯ menu once it is folded. Left out, it never folds (the primary action). */
  menu?: MenuEntry[];
  /** Pushes it, and the items after it, to the row's end. */
  end?: boolean;
  /** Takes the room the row has left (an open search field). Folding counts its CSS min-width. */
  grow?: boolean;
}

/** The ⋯ button's width before it was ever drawn: an icon button. */
const MORE_WIDTH = 32;

/**
 * Which items fold: none when the row fits `room`; otherwise the foldable ones, from the
 * last, until what is left and the ⋯ button fit. Items that cannot fold stay, fit or not.
 */
export function foldItems(widths: number[], foldable: boolean[], room: number, gap: number, moreWidth: number): boolean[] {
  const folded = widths.map(() => false);
  if (widths.length === 0) return folded;
  // Half a pixel of slack: layout widths are fractional.
  const fits = (width: number) => width <= room + 0.5;
  let total = widths.reduce((sum, width) => sum + width, 0) + gap * (widths.length - 1);
  if (fits(total)) return folded;
  total += gap + moreWidth;
  for (let index = widths.length - 1; index >= 0 && !fits(total); index -= 1) {
    if (!foldable[index]) continue;
    folded[index] = true;
    total -= widths[index] + gap;
  }
  return folded;
}

/**
 * A row of controls that folds, from the last, into a ⋯ menu (the kit's `Menu`) what does
 * not fit its width; the menu shows each folded item's `menu` rows. Give the row the room it
 * may take (`flex-1 min-w-0` in a bar): sized by its own content, it never folds.
 * `collapseOnPhone` folds every foldable item on a phone, whatever the room: by CSS, so the
 * server's render is already right (a phone's page header keeps its primary action and ⋯).
 */
export function ToolbarItems({
  items,
  collapseOnPhone = false,
  label,
  more,
  className,
  testId,
}: {
  items: ToolbarItem[];
  collapseOnPhone?: boolean;
  /** The ⋯ button's accessible name and tooltip. */
  label?: string;
  /** The ⋯ button's look; a ghost icon button by default. */
  more?: Pick<ButtonProps, 'variant' | 'className'>;
  className?: string;
  /** Names the row; the ⋯ button is `${testId}-more`. */
  testId?: string;
}) {
  const t = useTranslations('common');
  const moreLabel = label ?? t('more');
  const rootRef = useRef<HTMLDivElement>(null);
  // Last drawn width of each item and of the ⋯ button: a folded item has none to read.
  const widths = useRef(new Map<string, number>());
  const moreWidth = useRef(MORE_WIDTH);
  const [fitFolded, setFitFolded] = useState<ReadonlySet<string>>(() => new Set());
  // What to measure: the items' ids, and which of them may fold (the open tab may not).
  const ids = items.map((item) => (item.grow ? `${item.id}+` : item.id)).join('|');
  const foldableIds = items.filter((item) => item.menu).map((item) => item.id).join('|');
  const measureRef = useRef(() => {});

  useLayoutEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    const foldable = new Set(foldableIds.split('|'));
    measureRef.current = () => {
      const shown: string[] = [];
      for (const element of root.querySelectorAll<HTMLElement>(':scope > [data-toolbar-item]')) {
        const id = element.dataset.toolbarItem ?? '';
        shown.push(id);
        if (element.dataset.folded !== undefined) continue;
        // A growing item is as wide as the room it is given: it needs only its min-width.
        const width = element.dataset.grow === undefined
          ? element.getBoundingClientRect().width
          : parseFloat(getComputedStyle(element).minWidth) || 0;
        widths.current.set(id, width);
      }
      const drawn = root.querySelector<HTMLElement>(':scope > [data-toolbar-more]')?.getBoundingClientRect().width;
      if (drawn) moreWidth.current = drawn;
      const folded = foldItems(
        shown.map((id) => widths.current.get(id) ?? 0),
        shown.map((id) => foldable.has(id)),
        root.clientWidth,
        parseFloat(getComputedStyle(root).columnGap) || 0,
        moreWidth.current,
      );
      const next = new Set(shown.filter((_, index) => folded[index]));
      setFitFolded((current) =>
        current.size === next.size && [...next].every((id) => current.has(id)) ? current : next,
      );
    };
    measureRef.current();
  }, [ids, foldableIds]);

  // The row's room, and each item's own width (a search box that widens on focus). Subscribed
  // again only when the items change, not when one becomes foldable (a tab that is left).
  useLayoutEffect(() => {
    const root = rootRef.current;
    if (!root || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => measureRef.current());
    observer.observe(root);
    root.querySelectorAll(':scope > [data-toolbar-item]').forEach((element) => observer.observe(element));
    return () => observer.disconnect();
  }, [ids]);

  const isFolded = (item: ToolbarItem) => !!item.menu && fitFolded.has(item.id);
  // On a phone the menu also holds what the CSS folds there; elsewhere it is never opened.
  const menu = items.filter((item) => isFolded(item) || (collapseOnPhone && item.menu)).flatMap((item) => item.menu ?? []);
  const firstEnd = items.findIndex((item) => item.end && !isFolded(item));

  return (
    <div ref={rootRef} className={cn('flex min-w-0 items-center gap-2', className)} data-testid={testId}>
      {items.map((item, index) => (
        <div
          key={item.id}
          data-toolbar-item={item.id}
          data-folded={isFolded(item) ? '' : undefined}
          data-grow={item.grow ? '' : undefined}
          // A class, not `hidden`: the attribute loses to `flex` in the cascade.
          className={cn(
            isFolded(item) ? 'hidden' : item.grow ? 'flex min-w-40 flex-1 items-center' : 'flex shrink-0 items-center',
            collapseOnPhone && item.menu && 'phone:hidden',
            index === firstEnd && 'ml-auto',
          )}
        >
          {item.node}
        </div>
      ))}
      {menu.length > 0 ? (
        <div
          data-toolbar-more=""
          className={cn(
            items.some(isFolded) ? 'flex' : 'hidden phone:flex',
            'shrink-0 items-center',
            firstEnd < 0 && items.some((item) => item.end) && 'ml-auto',
          )}
        >
          <Menu
            align="end"
            items={menu}
            testId={testId ? `${testId}-more` : undefined}
            trigger={
              <Button variant="ghost" {...more} size="icon" aria-label={moreLabel} title={moreLabel}>
                <MoreHorizontal size={16} />
              </Button>
            }
          />
        </div>
      ) : null}
    </div>
  );
}
