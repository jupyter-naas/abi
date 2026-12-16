'use client';

/**
 * The Network tab's bar, drawn as the database views' (`ViewBar`): the modes as tabs on the
 * left, what the mode adds right after them, then its count, its search and its tools on the
 * right.
 */
import type { ReactNode } from 'react';
import { CalendarClock, Compass, Network, Route, type LucideIcon } from 'lucide-react';
import { cn } from '@/lib/utils';
import { EXPLORATION_MODES, type ExplorationMode } from '@/lib/graph-exploration';

const ICONS: Record<ExplorationMode, LucideIcon> = { explore: Compass, clusters: Network, paths: Route, timeline: CalendarClock };

export type NetworkBarSlots = {
  /** Right after the tabs: the mode's own choices (a layout, a grouping). */
  afterModes?: ReactNode;
  count?: string;
  search?: ReactNode;
  tools?: ReactNode;
};

export function NetworkBar({ mode, onMode, afterModes, count, search, tools }: NetworkBarSlots & { mode: ExplorationMode; onMode: (mode: ExplorationMode) => void }) {
  const description = EXPLORATION_MODES.find((item) => item.id === mode)?.description;
  return (
    <>
    <div className="graph-network-bar flex flex-nowrap items-center gap-2 border-b border-border/50 px-0">
      <div className="flex min-w-0 flex-1 items-center">
        <div className="flex min-w-0 items-center gap-0.5 overflow-x-auto" role="tablist" aria-label="Network modes">
          {EXPLORATION_MODES.map((item, index) => {
            const Icon = ICONS[item.id];
            const active = item.id === mode;
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => onMode(item.id)}
                className={cn(
                  'flex h-8 items-center gap-1.5 whitespace-nowrap px-2 text-sm transition-colors',
                  index === 0 && 'pl-0',
                  active ? 'border-b-2 border-foreground font-medium text-foreground' : 'border-b-2 border-transparent text-muted-foreground hover:text-foreground',
                )}
              >
                <Icon size={13} aria-hidden />
                {item.label}
                {item.planned ? (
                  <span className="graph-mode-planned" title={`Planned for ${item.planned}`}>
                    {item.planned}
                  </span>
                ) : null}
              </button>
            );
          })}
        </div>
        {afterModes ? <div className="ml-2 flex shrink-0 items-center gap-1">{afterModes}</div> : null}
      </div>
      <div className="ml-auto flex shrink-0 items-center gap-1 py-1">
        {count ? <span className="hidden pr-1 text-xs text-muted-foreground sm:inline" role="status">{count}</span> : null}
        {search}
        {tools}
      </div>
    </div>
    {description ? (
      <p className="graph-network-mode-help" aria-live="polite">
        {description}
      </p>
    ) : null}
    </>
  );
}

/** The bar's search box, as the database views' one. */
export const NETWORK_SEARCH_INPUT =
  'h-8 w-48 border bg-background pl-7 pr-2 text-xs focus:outline-none focus:w-72 focus:ring-0 focus-visible:ring-0 sm:w-64 sm:focus:w-[22rem]';
