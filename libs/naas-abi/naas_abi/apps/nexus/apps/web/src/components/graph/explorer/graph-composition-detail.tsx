'use client';

/**
 * Overview › composition (#2024): a bar's detail. Clicking a bucket, a class or a relationship
 * opens, in the middle of the page, the individuals it counts (a page at a time): each one
 * opens Explore centred on it (its page from the arrow at the end of its row), several picked
 * open Explore together, and a button leads on to the graph seeded with the whole bar.
 */
import { useEffect, useRef, useState } from 'react';
import { ArrowRight, ArrowUpRight, Loader2, Search } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { readGraph } from '@/hooks/use-graph-request';
import { explorerRequest, type ExplorerInstanceHit, type KnowledgeGraphTarget } from '@/lib/graph-explorer';

/** The individuals read at a time; the next ones come as the list is scrolled to its end. */
const PAGE = 100;
const localName = (uri: string) => uri.split(/[#/]/).filter(Boolean).pop() || uri;

/** What a bar counts: individuals of some classes, or the subjects of a relationship. */
export interface CompositionDetail {
  key: string;
  name: string;
  /** The bar's figure, and what it counts. */
  count: number;
  noun: string;
  color: string;
  border: string;
  classUris: string[];
  predicate?: string;
  /** Where "Open in graph" leads. */
  openLabel: string;
  onOpenGraph: () => void;
}

/** The instances read of a detail's page of individuals, narrowed by a search on the server. */
export function compositionDetailBody(graphUri: string | string[], detail: CompositionDetail, offset: number, search = ''): Record<string, unknown> {
  return { graph_uris: ([] as string[]).concat(graphUri), class_uris: detail.classUris, search, offset, limit: PAGE, ...(detail.predicate ? { predicate: detail.predicate } : {}) };
}

export function GraphCompositionDetail({
  target,
  graphUri,
  detail,
  onClose,
  onExploreIndividuals,
  onOpenIndividual,
}: {
  target: KnowledgeGraphTarget;
  /** One graph, or several (none: every graph). */
  graphUri: string | string[];
  detail: CompositionDetail;
  onClose: () => void;
  /** Explore seeded with individuals: the one of a row, or those picked. */
  onExploreIndividuals: (uris: string[]) => void;
  /** An individual's own page; none on the platform. */
  onOpenIndividual?: (uri: string) => void;
}) {
  const [items, setItems] = useState<ExplorerInstanceHit[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [typed, setTyped] = useState('');
  const [picked, setPicked] = useState<string[]>([]);
  const pick = (uri: string) => setPicked((current) => (current.includes(uri) ? current.filter((item) => item !== uri) : [...current, uri]));
  const [search, setSearch] = useState('');
  // The graphs as one value: a new array of the same graphs reads nothing again.
  const graphKey = ([] as string[]).concat(graphUri).join('\n');
  // The search reads the server (all the individuals, not only those listed), once typing pauses.
  useEffect(() => {
    const id = window.setTimeout(() => {
      setSearch(typed.trim());
      setOffset(0);
    }, 300);
    return () => window.clearTimeout(id);
  }, [typed]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    const read = explorerRequest(target, 'instances', compositionDetailBody(graphKey.split('\n').filter(Boolean), detail, offset, search));
    readGraph<{ items: ExplorerInstanceHit[]; has_more: boolean }>(read.endpoint, JSON.stringify(read.body), controller.signal)
      .then((page) => {
        if (controller.signal.aborted) return;
        setItems((current) => (offset ? [...current, ...page.items] : page.items));
        setHasMore(page.has_more);
        setLoading(false);
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        setError(reason instanceof Error ? reason.message : 'Could not read the individuals.');
        setLoading(false);
      });
    return () => controller.abort();
  }, [target, graphKey, detail, offset, search]);

  // Scrolled to the end of the list: the next page, as "Load more" would.
  const end = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const element = end.current;
    if (!element || !hasMore || loading || error || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) setOffset(items.length);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [hasMore, loading, error, items.length]);

  const shown = items.length.toLocaleString();
  return (
    <Dialog
      open
      size="lg"
      onClose={onClose}
      data-composition-detail=""
      title={
        <span className="inline-flex items-center gap-2">
          <span className="ontology-bfo-bucket-swatch mt-0.5" style={{ backgroundColor: detail.color, borderColor: detail.border }} aria-hidden />
          {detail.name}
        </span>
      }
      description={`${detail.count.toLocaleString()} ${detail.noun}${items.length ? ` · ${shown}${hasMore ? '+' : ''} ${items.length === 1 && !hasMore ? 'individual' : 'individuals'} listed` : ''}`}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
          <Button
            variant={picked.length ? 'secondary' : 'primary'}
            onClick={() => {
              detail.onOpenGraph();
              onClose();
            }}
          >
            {detail.openLabel}
            {picked.length ? null : <ArrowRight size={14} aria-hidden="true" />}
          </Button>
          {picked.length ? (
            <Button
              onClick={() => {
                onExploreIndividuals(picked);
                onClose();
              }}
            >
              Explore {picked.length} selected
              <ArrowRight size={14} aria-hidden="true" />
            </Button>
          ) : null}
        </>
      }
    >
      <label className="graph-composition-detail-search">
        <Search size={14} aria-hidden="true" />
        <Input
          type="search"
          data-autofocus=""
          value={typed}
          placeholder="Search the individuals…"
          aria-label={`Search the individuals of ${detail.name}`}
          onChange={(event) => setTyped(event.target.value)}
        />
      </label>
      {error ? (
        <p className="text-destructive" role="alert">
          {error}
        </p>
      ) : !items.length && !loading ? (
        <p className="text-muted-foreground">{search ? `No individual matches “${search}”.` : 'No individual to list.'}</p>
      ) : (
        <ul className="ontology-bfo-bucket-detail-list graph-composition-detail-list" aria-label={`Individuals of ${detail.name}`}>
          {items.map((item) => {
            const text = (
              <span className="ontology-bfo-bucket-detail-text">
                <span className="ontology-bfo-bucket-detail-name">{item.label || localName(item.uri)}</span>
                <span className="ontology-bfo-bucket-detail-sub">
                  {item.class_label ? `${item.class_label} · ` : ''}
                  {item.uri}
                </span>
              </span>
            );
            return (
              <li key={`${item.graph_uri}|${item.uri}`} className="graph-composition-detail-item">
                <input
                  type="checkbox"
                  className="graph-composition-detail-pick"
                  checked={picked.includes(item.uri)}
                  aria-label={`Select ${item.label || localName(item.uri)}`}
                  onChange={() => pick(item.uri)}
                />
                <button
                  type="button"
                  className="ontology-bfo-bucket-detail-row"
                  title={`Explore the graph around ${item.label || localName(item.uri)}`}
                  onClick={() => {
                    onExploreIndividuals([item.uri]);
                    onClose();
                  }}
                >
                  {text}
                </button>
                {onOpenIndividual ? (
                  <button
                    type="button"
                    className="graph-icon-button graph-composition-detail-page"
                    aria-label={`Open the page of ${item.label || localName(item.uri)}`}
                    title="Open its page"
                    onClick={() => {
                      onOpenIndividual(item.uri);
                      onClose();
                    }}
                  >
                    <ArrowUpRight size={14} aria-hidden="true" />
                  </button>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
      {loading ? (
        <p className="graph-browser-muted inline-flex items-center gap-2">
          <Loader2 size={14} className="animate-spin" aria-hidden="true" /> Reading the individuals…
        </p>
      ) : hasMore && !error ? (
        <Button variant="ghost" size="sm" className="mt-2" onClick={() => setOffset(items.length)}>
          Load more
        </Button>
      ) : null}
      <div ref={end} aria-hidden="true" className="h-px" />
    </Dialog>
  );
}
