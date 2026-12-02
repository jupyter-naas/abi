'use client';

/**
 * The Search tab: the `k` vectors nearest to a query, with their scores. Three modes: a vector
 * (pasted as JSON, of the collection's dimension), a stored vector's id ("more like this", also
 * offered from a row of the Vectors tab) and a text, embedded with the model the collection
 * records: without one, Text is disabled and the tab says so.
 *
 * The page holds the form (`draft`) so a row's "More like this" fills it; `runToken` asks the
 * panel to run the query the draft holds (bumped by that row).
 */
import { useEffect, useId, useRef, useState } from 'react';
import { ScanSearch, Search } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Field } from '@/components/ui/field';
import { Input, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import type { VectorsApi } from './vectors-api';
import { cellText, formatScore, searchQuery, TEXT_SEARCH_UNAVAILABLE, type SearchDraft } from './vectors-model';
import type { VectorCollection, VectorSearchMode, VectorSearchResult } from './vectors-types';

export function SearchResults({
  result,
  onMoreLikeThis,
}: {
  result: VectorSearchResult;
  onMoreLikeThis?: (id: string) => void;
}) {
  if (result.hits.length === 0)
    return <EmptyState framed icon={<Search size={20} />} title="No match" description="The collection holds no vector near this query." />;
  return (
    <div className="org-settings-users-table-wrap">
      <table className="org-settings-users-table" aria-label="Search results">
        <thead>
          <tr>
            <th className="w-14">#</th>
            <th>ID</th>
            <th>Score</th>
            <th>Payload</th>
            <th>Metadata</th>
            {onMoreLikeThis ? <th aria-label="Actions" /> : null}
          </tr>
        </thead>
        <tbody>
          {result.hits.map((hit, index) => (
            <tr key={hit.id} data-hit={hit.id}>
              <td className="text-muted-foreground tabular-nums">{index + 1}</td>
              <td className="vector-id">{hit.id}</td>
              <td className="tabular-nums" data-score="">
                {formatScore(hit.score)}
              </td>
              <td>
                <span className="vector-cell" title={cellText(hit.payload)}>
                  {hit.payload && Object.keys(hit.payload).length > 0 ? cellText(hit.payload) : '—'}
                </span>
              </td>
              <td>
                <span className="vector-cell" title={cellText(hit.metadata)}>
                  {hit.metadata && Object.keys(hit.metadata).length > 0 ? cellText(hit.metadata) : '—'}
                </span>
              </td>
              {onMoreLikeThis ? (
                <td className="text-right">
                  <Button size="sm" variant="ghost" onClick={() => onMoreLikeThis(hit.id)} data-action="more-like-this">
                    <ScanSearch size={14} aria-hidden="true" />
                    More like this
                  </Button>
                </td>
              ) : null}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function VectorSearchPanel({
  api,
  collection,
  draft,
  onDraftChange,
  runToken = 0,
  onMoreLikeThis,
}: {
  api: VectorsApi;
  /** Its dimension (a pasted vector's length) and `text_search` (Text enabled). */
  collection: Pick<VectorCollection, 'name' | 'dimension' | 'text_search'>;
  draft: SearchDraft;
  onDraftChange: (draft: SearchDraft) => void;
  /** Bumped to run the draft's query at once (a row's "More like this"). */
  runToken?: number;
  /** A result's "More like this": the page fills the draft with its id and bumps `runToken`. */
  onMoreLikeThis?: (id: string) => void;
}) {
  const inputId = useId();
  const kId = useId();
  const textSearch = !!collection.text_search;
  const [result, setResult] = useState<VectorSearchResult | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const controller = useRef<AbortController | null>(null);

  const run = async (from: SearchDraft = draft) => {
    const built = searchQuery(from, { dimension: collection.dimension, textSearch });
    if ('error' in built) {
      setProblem(built.error);
      return;
    }
    controller.current?.abort();
    const mine = new AbortController();
    controller.current = mine;
    setProblem(null);
    setRunning(true);
    try {
      const found = await api.search(collection.name, built.query, mine.signal);
      if (!mine.signal.aborted) setResult(found);
    } catch (failure) {
      if (!mine.signal.aborted) {
        setResult(null);
        setProblem(failure instanceof Error ? failure.message : 'The search failed.');
      }
    } finally {
      if (!mine.signal.aborted) setRunning(false);
    }
  };

  // A row's "More like this": the draft holds its id, run it once.
  const lastToken = useRef(0);
  useEffect(() => {
    if (runToken === 0 || runToken === lastToken.current) return;
    lastToken.current = runToken;
    void run(draft);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runToken]);

  useEffect(() => () => controller.current?.abort(), []);

  const modes: TabItem<VectorSearchMode>[] = [
    { id: 'vector', label: 'Vector' },
    { id: 'id', label: 'More like this' },
    { id: 'text', label: 'Text', disabled: !textSearch },
  ];
  const set = (patch: Partial<SearchDraft>) => {
    setProblem(null);
    onDraftChange({ ...draft, ...patch });
  };

  return (
    <div className="vector-collection-panel" data-search-mode={draft.mode}>
      <form
        className="vector-search-form"
        onSubmit={(event) => {
          event.preventDefault();
          void run();
        }}
      >
        <Tabs items={modes} value={draft.mode} onChange={(mode) => set({ mode })} variant="segmented" label="Search by" className="w-fit" />
        {!textSearch ? (
          <p className="text-xs text-muted-foreground" data-text-search="off">
            {TEXT_SEARCH_UNAVAILABLE}
          </p>
        ) : null}
        {draft.mode === 'vector' ? (
          <Field
            label="Vector"
            htmlFor={inputId}
            hint={
              collection.dimension !== null
                ? `A JSON array of ${collection.dimension} numbers.`
                : 'A JSON array of numbers.'
            }
          >
            <Textarea
              id={inputId}
              value={draft.vector}
              onChange={(event) => set({ vector: event.target.value })}
              placeholder="[0.12, -0.04, …]"
              spellCheck={false}
              data-field="vector"
            />
          </Field>
        ) : draft.mode === 'id' ? (
          <Field label="Vector ID" htmlFor={inputId} hint="The vectors nearest to this stored one (itself left out).">
            <Input
              id={inputId}
              value={draft.id}
              onChange={(event) => set({ id: event.target.value })}
              spellCheck={false}
              data-field="id"
            />
          </Field>
        ) : (
          <Field
            label="Text"
            htmlFor={inputId}
            hint="Embedded with the collection's model, then searched as a vector."
          >
            <Input id={inputId} value={draft.text} onChange={(event) => set({ text: event.target.value })} data-field="text" />
          </Field>
        )}
        <div className="flex items-end gap-3">
          <Field label="Top k" htmlFor={kId}>
            <Input
              id={kId}
              inputMode="numeric"
              className="vector-search-k"
              value={draft.k}
              onChange={(event) => set({ k: event.target.value })}
              data-field="k"
            />
          </Field>
          <Button type="submit" disabled={running} data-action="search">
            {running ? <Spinner size={14} /> : <Search size={14} aria-hidden="true" />}
            Search
          </Button>
        </div>
        {problem ? <Notice tone="error">{problem}</Notice> : null}
      </form>
      {result ? <SearchResults result={result} onMoreLikeThis={onMoreLikeThis} /> : null}
    </div>
  );
}
