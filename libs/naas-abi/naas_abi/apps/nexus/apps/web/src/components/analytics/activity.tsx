'use client';

import { useMemo } from 'react';
import {
  AlertCircle,
  Cpu,
  Eye,
  ListFilter,
  ShieldCheck,
  ShieldX,
  Zap,
  type LucideIcon,
} from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { cn } from '@/lib/utils';
import { SearchableFilter } from './filters';
import { formatDateTime, workspaceLabel } from './format';
import { ALL } from './scope';
import type {
  ActivityCategory,
  ActivityEvent,
  ActivityFacets,
  ActivityOutcome,
} from './types';

/**
 * Activity (#2136): an account's or a scope's attributed EventService records, with the
 * same filters and feed in Account Usage and in organization and workspace Analytics.
 * Categories group the types: a person's actions, their navigation (the tracker),
 * IAM's access checks and the platform's technical effects (off by default).
 */
export const CATEGORY_ORDER: ActivityCategory[] = ['activity', 'interaction', 'access', 'system'];
export const DEFAULT_CATEGORIES: ActivityCategory[] = ['activity', 'interaction'];
/** The services named in the page's language (`analytics.activity.services`); Nexus is a name. */
const NAMED_SERVICES = ['iam', 'identity', 'object_storage', 'platform', 'model_registry'] as const;
type NamedService = (typeof NAMED_SERVICES)[number];

export interface ActivitySelection {
  categories: ActivityCategory[];
  /** A type's filter value, or `ALL`. */
  type: string;
  /** `ALL`, or only the denied or failed records. */
  outcome: typeof ALL | Exclude<ActivityOutcome, 'success'>;
}

export const DEFAULT_ACTIVITY_SELECTION: ActivitySelection = {
  categories: DEFAULT_CATEGORIES,
  type: ALL,
  outcome: ALL,
};

/** The selection as the API's query (comma-separated lists; `all` lifts the categories). */
export function activityParams(selection: ActivitySelection): Record<string, string> {
  const every = CATEGORY_ORDER.every((c) => selection.categories.includes(c));
  const params: Record<string, string> = {
    categories: every ? 'all' : CATEGORY_ORDER.filter((c) => selection.categories.includes(c)).join(','),
  };
  if (selection.type !== ALL) params.types = selection.type;
  if (selection.outcome !== ALL) params.outcomes = selection.outcome;
  return params;
}

/** A category toggled, never leaving none: the last one stays on. */
export function toggleCategory(selected: ActivityCategory[], category: ActivityCategory): ActivityCategory[] {
  if (selected.includes(category)) {
    return selected.length === 1 ? selected : selected.filter((c) => c !== category);
  }
  return CATEGORY_ORDER.filter((c) => c === category || selected.includes(c));
}

/**
 * A feed's pages one after the other, each record once. Pages are read by offset over
 * a live, newest-first feed: a record that arrives between two reads shifts the next
 * page, whose first rows were already shown.
 */
export function feedRows(pages: ActivityEvent[][]): ActivityEvent[] {
  const seen = new Set<string>();
  return pages.flat().filter((event) => !seen.has(event.id) && Boolean(seen.add(event.id)));
}

/** A service's name: the catalog's for the ones it knows, else its API name made readable. */
export function serviceLabel(service: string): Text {
  if ((NAMED_SERVICES as readonly string[]).includes(service)) {
    return msg(`analytics.activity.services.${service as NamedService}`);
  }
  if (service === 'nexus') return 'Nexus';
  const words = service.replace(/_/g, ' ').trim();
  return words ? words[0].toUpperCase() + words.slice(1) : service;
}

const chipClass = (active: boolean) =>
  cn(
    'flex h-9 shrink-0 items-center gap-1.5 whitespace-nowrap border-e border-border px-3 text-sm font-medium transition-colors last:border-e-0',
    active ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:bg-muted hover:text-foreground'
  );

export function ActivityFilterBar({
  facets,
  value,
  onChange,
}: {
  facets: ActivityFacets | null;
  value: ActivitySelection;
  onChange: (next: ActivitySelection) => void;
}) {
  const t = useTranslations('analytics.activity');
  const text = useText();
  const format = useFormatter();
  const counts = useMemo(
    () => Object.fromEntries((facets?.categories ?? []).map((c) => [c.name, c.count])) as Partial<Record<ActivityCategory, number>>,
    [facets]
  );
  const types = useMemo(
    () =>
      (facets?.types ?? [])
        .filter((t) => value.categories.includes(t.category))
        .map((t) => ({
          id: t.key,
          label: t.label,
          leading: <span className="w-16 flex-shrink-0 truncate text-xs text-muted-foreground">{text(serviceLabel(t.service))}</span>,
        })),
    [facets, value.categories, text]
  );
  const problems = (facets?.outcomes ?? []).filter((o) => o.name !== 'success' && o.count > 0);

  return (
    <div className="flex flex-wrap items-center gap-3">
      <div
        role="group"
        aria-label={t('categoriesLabel')}
        className="flex max-w-full items-center overflow-x-auto border border-border bg-card"
      >
        {CATEGORY_ORDER.map((category) => {
          const active = value.categories.includes(category);
          return (
            <button
              key={category}
              type="button"
              aria-pressed={active}
              onClick={() =>
                onChange({ ...value, categories: toggleCategory(value.categories, category), type: ALL })
              }
              className={chipClass(active)}
            >
              {t(`categories.${category}`)}
              <span className="text-xs tabular-nums opacity-70">{format.number(counts[category] ?? 0)}</span>
            </button>
          );
        })}
      </div>
      <SearchableFilter
        value={value.type}
        onChange={(type) => onChange({ ...value, type })}
        options={types}
        icon={ListFilter}
        allLabel={t('allTypes')}
        searchPlaceholder={t('searchTypes')}
        clearLabel={t('clearType')}
      />
      {(problems.length > 0 || value.outcome !== ALL) && (
        <div role="radiogroup" aria-label={t('outcome')} className="flex max-w-full items-center overflow-x-auto border border-border bg-card">
          {([ALL, 'denied', 'failure'] as const).map((outcome) => (
            <button
              key={outcome}
              type="button"
              role="radio"
              aria-checked={value.outcome === outcome}
              onClick={() => onChange({ ...value, outcome })}
              className={chipClass(value.outcome === outcome)}
            >
              {outcome === ALL ? t('anyOutcome') : t(`outcomes.${outcome}`)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

const NEUTRAL = 'bg-muted text-muted-foreground';
const MARKED = 'bg-primary/10 text-primary';
const ALERT = 'bg-destructive/10 text-destructive';

function eventLook(event: ActivityEvent): { icon: LucideIcon; tone: string } {
  if (event.outcome === 'failure') return { icon: AlertCircle, tone: ALERT };
  if (event.outcome === 'denied') return { icon: ShieldX, tone: ALERT };
  switch (event.category) {
    case 'interaction':
      return { icon: Eye, tone: NEUTRAL };
    case 'access':
      return { icon: ShieldCheck, tone: NEUTRAL };
    case 'system':
      return { icon: Cpu, tone: NEUTRAL };
    default:
      return { icon: Zap, tone: MARKED };
  }
}

export function ActivityFeedList({
  events,
  timeZone,
  showPeople = false,
}: {
  events: ActivityEvent[];
  timeZone: string;
  showPeople?: boolean;
}) {
  const t = useTranslations('analytics.activity');
  const text = useText();
  const format = useFormatter();
  return (
    <ul className="-mx-5 -my-5 divide-y divide-border/50">
      {events.map((event) => {
        const { icon: Icon, tone } = eventLook(event);
        const details = [
          showPeople ? event.user_email : null,
          // Navigation is the app's own: its service says nothing more.
          event.category === 'interaction' ? null : text(serviceLabel(event.service)),
          event.workspace_name ? workspaceLabel(event) : null,
        ].filter(Boolean);
        return (
          <li key={event.id} className="flex items-start gap-3 px-5 py-3 text-sm">
            <span aria-hidden className={cn('inline-flex h-[26px] w-[26px] flex-shrink-0 items-center justify-center', tone)}>
              <Icon size={14} />
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <span className="font-medium text-foreground">{event.label}</span>
                {event.outcome !== 'success' && (
                  <span className="text-xs font-medium text-destructive">{t(`outcomes.${event.outcome}`)}</span>
                )}
                {event.page_path && <span dir="ltr" className="break-all text-xs text-muted-foreground">{event.page_path}</span>}
              </div>
              <div className="mt-0.5 truncate text-xs text-muted-foreground">{details.join(' · ')}</div>
            </div>
            <div className="shrink-0 text-end text-xs text-muted-foreground">{formatDateTime(format, event.timestamp, timeZone)}</div>
          </li>
        );
      })}
    </ul>
  );
}

export function ShowMore({
  shown,
  total,
  loading,
  onMore,
}: {
  shown: number;
  total: number;
  loading: boolean;
  onMore: () => void;
}) {
  const t = useTranslations('analytics.activity');
  const tc = useTranslations('common');
  if (shown >= total) return null;
  return (
    <div className="-mx-5 -mb-5 mt-5 flex items-center justify-between border-t border-border/50 px-5 py-3 text-xs text-muted-foreground">
      <span>{t('shownOf', { shown, total })}</span>
      <button
        type="button"
        onClick={onMore}
        disabled={loading}
        className="font-medium text-primary hover:underline disabled:opacity-50"
      >
        {loading ? tc('loading') : tc('showMore')}
      </button>
    </div>
  );
}
