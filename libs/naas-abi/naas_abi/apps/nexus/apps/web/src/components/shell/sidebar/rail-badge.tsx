'use client';

/**
 * A badge on an item of the first sidebar (the rail): something there needs looking at.
 * Each section that has one says so here (`useRailBadges`); the rail draws it on the icon,
 * or at the end of the row when the rail shows labels, and says it to screen readers.
 */
import { cn } from '@/lib/utils';
import type { SidebarSection } from '@/stores/workspace';
import { failuresBadge, useWorkspaceOrchestrations } from '@/components/orchestrations/workspace-orchestrations';

export type RailBadge = {
  /** What it shows: a count ("3", "50+"). */
  text: string;
  /** What it means, for the tip and screen readers. */
  title: string;
};

export type RailBadges = Partial<Record<SidebarSection, RailBadge>>;

/** The orchestrations' failed runs not seen yet, as a badge. */
export function orchestrationsBadge(text: string | null): RailBadge | null {
  if (!text) return null;
  return { text, title: `${text} failed ${text === '1' ? 'run' : 'runs'} since you last looked` };
}

/** Every section's badge in the current workspace. */
export function useRailBadges(): RailBadges {
  const orchestrations = useWorkspaceOrchestrations();
  const badge = orchestrationsBadge(failuresBadge(orchestrations?.failures ?? null));
  return badge ? { orchestrations: badge } : {};
}

/** The item's accessible name, its badge said after it. */
export function railLabel(label: string, badge: RailBadge | null | undefined): string {
  return badge ? `${label}, ${badge.title}` : label;
}

export function RailBadgeMark({ badge, labeled }: { badge: RailBadge | null | undefined; labeled: boolean }) {
  if (!badge) return null;
  return (
    <span
      aria-hidden="true"
      data-rail-badge=""
      title={badge.title}
      className={cn(
        'pointer-events-none flex h-4 min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[10px] font-semibold leading-none text-destructive-foreground',
        labeled ? 'ml-auto' : 'absolute -right-1 -top-1 ring-2 ring-background',
      )}
    >
      {badge.text}
    </span>
  );
}
