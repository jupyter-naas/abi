'use client';

import Link from 'next/link';
import { Loader2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { displayUrl, isWebUrl, type SearchTopic, type TopicResultItem } from '@/lib/search-topics';
import { SparqlDisclosure } from './sparql-disclosure';
import { Highlight } from './highlight';
import { TopicAvatar } from './topic-avatar';

/**
 * The results list, one row per individual as in Apps, Agents or Chats: picture
 * (the topic's image query), title, subtitle and the topic's metadata rows.
 * Opening a row shows it in the topic's detail tab.
 */
export function TopicResults({
  topic, query, highlight = query, items, loading, error, hasMore, total = null, sparql, selected, hrefFor, onMore,
}: {
  topic: SearchTopic;
  query: string;
  /** The words to mark; empty when the search box was cleared (the query may lag behind it). */
  highlight?: string;
  items: TopicResultItem[];
  loading: boolean;
  error: string | null;
  hasMore: boolean;
  /** Every match, not only the pages loaded so far. */
  total?: number | null;
  sparql: string;
  selected: string | null;
  hrefFor: (uri: string) => string;
  onMore: () => void;
}) {
  const t = useTranslations('search.topic');
  const tc = useTranslations('common');
  const shownCount = total ?? items.length;
  const noun = (shownCount === 1 ? topic.label : topic.plural_label).toLowerCase();
  const countLabel = `${total ?? `${items.length}${hasMore ? '+' : ''}`}`;
  return (
    <div className="flex min-h-0 flex-col gap-2">
      <div className="flex items-center justify-between gap-2 px-1 text-xs text-muted-foreground">
        <span aria-live="polite">
          {loading && !items.length
            ? tc('searching')
            : query
              ? t('countMatching', { count: countLabel, noun, query })
              : t('count', { count: countLabel, noun })}
        </span>
        <SparqlDisclosure sparql={sparql} className="text-right" />
      </div>

      {error && <div role="alert" className="rounded-lg border border-red-500/20 bg-red-500/10 p-3 text-sm text-red-500">{error}</div>}

      {!loading && !error && items.length === 0 && (
        <div className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
          {query
            ? t('noneMatching', { noun: topic.plural_label.toLowerCase(), query })
            : t('none', { noun: topic.plural_label.toLowerCase() })}
        </div>
      )}

      <ul className="space-y-1.5">
        {items.map(item => (
          <li key={item.uri}>
            <Link
              href={hrefFor(item.uri)}
              scroll={false}
              aria-current={selected === item.uri ? 'true' : undefined}
              className={cn(
                'flex w-full gap-3 rounded-lg border bg-card p-3 text-left transition-colors hover:border-workspace-accent',
                selected === item.uri && 'border-workspace-accent',
              )}
            >
              <TopicAvatar label={item.title} image={item.image} size={40} />
              <div className="min-w-0 flex-1">
                <div className="truncate text-sm font-medium"><Highlight text={item.title} query={highlight} /></div>
                {item.subtitle && <div className="truncate text-xs text-muted-foreground"><Highlight text={item.subtitle} query={highlight} /></div>}
                <TopicRows rows={item.rows} query={highlight} />
                {item.snippet && <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground"><Highlight text={item.snippet} query={highlight} /></p>}
              </div>
            </Link>
          </li>
        ))}
      </ul>

      {hasMore && (
        <button
          type="button"
          onClick={onMore}
          disabled={loading}
          className="mx-auto flex items-center gap-2 rounded-lg bg-secondary px-3 py-1.5 text-xs font-medium hover:bg-secondary/80 disabled:opacity-60"
        >
          {loading && <Loader2 size={12} className="animate-spin" />} {tc('showMore')}
        </button>
      )}
    </div>
  );
}

/** A result's metadata rows (Organization, Role, LinkedIn…); web addresses open in a new tab. */
export function TopicRows({ rows, query }: { rows?: { id: string; label: string; value: string }[] | null; query?: string | null }) {
  if (!rows?.length) return null;
  return (
    <dl className="mt-1 flex flex-wrap gap-x-4 gap-y-0.5 text-xs">
      {rows.map(row => (
        <div key={row.id} className="flex min-w-0 max-w-full gap-1">
          <dt className="flex-shrink-0 text-muted-foreground">{row.label}</dt>
          <dd className="truncate">
            {isWebUrl(row.value) ? <ExternalValue url={row.value} /> : <Highlight text={row.value} query={query} />}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/**
 * A web address inside a result card. The card is itself a link, and a link
 * cannot hold another, so this opens the address in a new tab on its own click.
 */
function ExternalValue({ url }: { url: string }) {
  const open = (event: React.SyntheticEvent) => {
    event.preventDefault();
    event.stopPropagation();
    window.open(url, '_blank', 'noopener,noreferrer');
  };
  return (
    <span
      role="link"
      tabIndex={0}
      title={url}
      onClick={open}
      onKeyDown={event => { if (event.key === 'Enter') open(event); }}
      className="cursor-pointer text-workspace-accent hover:underline"
    >
      {displayUrl(url)}
    </span>
  );
}
