'use client';

import { Children, Fragment, isValidElement, type ReactElement, type ReactNode } from 'react';
import { cn } from '@/lib/utils';
import { ToolbarItems, type ToolbarItem } from './toolbar';

/** How many controls `actions` draws: a fragment counts what it holds. */
export function countActions(node: ReactNode): number {
  return Children.toArray(node).reduce<number>(
    (count, child) =>
      count +
      (isValidElement(child) && child.type === Fragment
        ? countActions((child as ReactElement<{ children?: ReactNode }>).props.children)
        : 1),
    0,
  );
}

/**
 * PageHeader's wrap rule, for a header the kit does not draw (a page section's): the text keeps
 * 20rem, then the actions wrap under it rather than squeeze it to a column one word wide.
 */
export const headerWrap = {
  row: 'flex flex-wrap justify-between',
  text: 'min-w-0 flex-[1_1_20rem]',
} as const;

/**
 * A page's (or a full-width pane's) title line: optional leading element (back button,
 * avatar), title, count badge, description, then actions pinned top-right.
 *
 * When the title and the actions do not fit side by side, the actions wrap under the
 * description; on a phone they always take their own row, under the text, so the description
 * keeps the full width. `secondary` actions sit left of `actions`; on a phone they fold into a
 * ⋯ menu as soon as the header would show more than two actions.
 */
export function PageHeader({
  title,
  badge,
  description,
  actions,
  secondary,
  leading,
  className,
}: {
  title: ReactNode;
  /** Shown next to the title, e.g. "9 enabled". */
  badge?: ReactNode;
  description?: ReactNode;
  /** The primary action(s): always shown. */
  actions?: ReactNode;
  /** Secondary actions (Reload, Export…), each with its ⋯ menu rows. */
  secondary?: ToolbarItem[];
  leading?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn(headerWrap.row, 'items-start gap-x-4 gap-y-3', className)}>
      <div className={cn(headerWrap.text, 'flex items-start gap-3')}>
        {leading}
        <div className="min-w-0">
          <div className="flex min-w-0 items-center gap-2">
            <h2 dir="auto" className="truncate text-lg font-semibold text-foreground own-direction">{title}</h2>
            {badge !== undefined && badge !== null ? (
              <span className="inline-flex shrink-0 items-center bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">
                {badge}
              </span>
            ) : null}
          </div>
          {description ? <p className="mt-0.5 text-sm text-muted-foreground">{description}</p> : null}
        </div>
      </div>
      {actions || secondary?.length ? (
        <div className="flex min-w-0 max-w-full flex-wrap items-center justify-end gap-2 phone:basis-full phone:justify-start">
          {secondary?.length ? (
            <ToolbarItems
              items={secondary}
              collapseOnPhone={countActions(actions) + secondary.length > 2}
              more={{ variant: 'secondary', className: 'h-9 w-9' }}
            />
          ) : null}
          {actions}
        </div>
      ) : null}
    </div>
  );
}
