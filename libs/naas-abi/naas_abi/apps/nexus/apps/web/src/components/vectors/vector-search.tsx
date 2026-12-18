'use client';

/**
 * The Search tab: one text, searched two ways. Semantic (the default) embeds it with the
 * collection's model and ranks the nearest vectors by the collection's distance, keeping those
 * at or above an optional minimum score; Keyword finds the vectors whose text fields hold every
 * word, narrowed by exact filters (unranked), and is hidden when the store cannot.
 *
 * The results are a settings table (the Table tab's): the rank, the score, a readable title
 * (`full_name`, `name`, `title`, `label`, else the id) and the point's metadata as indented
 * JSON, without the `embedding_*` keys and the long `text`: its first two lines show under the
 * title, and "More" opens it whole under the row. The headers are written as labels ("Score",
 * "Metadata"), centred.
 *
 * A search can come from the page's URL (`initialSearch`: run once on opening, and again when it
 * changes), and each one run is told to the page (`onSearched`), which writes it there.
 */
import { Fragment, useEffect, useId, useMemo, useRef, useState } from 'react';
import { Search } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Field } from '@/components/ui/field';
import { Input, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import {
  SettingsTableHead,
  SettingsTableNoMatch,
  useSettingsTable,
  type SettingsColumn,
} from '@/components/settings/users-table/settings-table';
import { TablePager } from '@/components/settings/users-table/table-pager';
import type { VectorsApi } from './vectors-api';
import {
  formatScore,
  METADATA_LABEL,
  shownMetadataJson,
  hitText,
  hitTitle,
  markedParts,
  queryTerms,
  searchQuery,
  TEXT_SEARCH_UNAVAILABLE,
  type SearchDraft,
  type TextSearchMode,
} from './vectors-model';
import type { VectorCollection, VectorHit, VectorSearchResult } from './vectors-types';
import '@/app/organizations/[orgId]/settings/users/users.css';

type HitColumn = 'rank' | 'score' | 'title' | 'metadata';

interface HitRow {
  rank: number;
  hit: VectorHit;
  title: string;
  metadata: string;
  text: string;
}

/** A search as the page keeps it (its URL): the text and the mode. */
export interface SearchRun {
  text: string;
  mode: TextSearchMode;
}

const runKey = (run: SearchRun) => `${run.mode}\u0000${run.text}`;

/** What "More" says it opens. */
export const FULL_TEXT_HINT = 'The full text of the indexed document';

/** The results' columns; a keyword search is unranked: no score. `hint`: next to Metadata. */
export function hitColumns(ranked: boolean, hint?: string | null): SettingsColumn<HitColumn>[] {
  return [
    { id: 'rank', label: '#', className: 'w-14' },
    ...(ranked ? [{ id: 'score' as const, label: 'Score', className: 'w-24' }] : []),
    { id: 'title', label: 'Title', className: 'vector-hits-col-title' },
    {
      id: 'metadata',
      label: hint ? `${METADATA_LABEL} (${hint})` : METADATA_LABEL,
      sortable: false,
      className: 'vector-hits-col-metadata',
    },
  ];
}

/** `text` with the query's words marked (yellow). */
function Marked({ text, terms }: { text: string; terms: string[] }) {
  return (
    <>
      {markedParts(text, terms).map((part, index) =>
        part.match ? (
          <mark key={index} className="vector-hit-mark" data-hit-mark="">
            {part.text}
          </mark>
        ) : (
          <Fragment key={index}>{part.text}</Fragment>
        ),
      )}
    </>
  );
}

export function SearchResults({
  result,
  metadataHint,
  query = '',
}: {
  result: VectorSearchResult;
  metadataHint?: string | null;
  /** The text searched: its words are marked in the hits. */
  query?: string;
}) {
  const ranked = result.mode !== 'keyword';
  const terms = useMemo(() => queryTerms(query), [query]);
  const columns = useMemo(() => hitColumns(ranked, metadataHint), [ranked, metadataHint]);
  const rows = useMemo<HitRow[]>(
    () =>
      result.hits.map((hit, index) => ({
        rank: index + 1,
        hit,
        title: hitTitle(hit),
        metadata: shownMetadataJson(hit),
        text: hitText(hit),
      })),
    [result],
  );
  const table = useSettingsTable({
    rows,
    columns,
    cellValues: (row: HitRow, column: HitColumn) => {
      if (column === 'rank') return [String(row.rank)];
      if (column === 'score') return [formatScore(row.hit.score)];
      if (column === 'title') return [row.title];
      return [];
    },
    searchTexts: (row: HitRow) => [row.title, row.metadata],
    sortValue: (row: HitRow, column: HitColumn) =>
      column === 'rank' ? row.rank : column === 'score' ? row.hit.score : column === 'title' ? row.title : '',
    initialSort: 'rank',
  });
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set());
  const toggle = (id: string) =>
    setOpened((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  if (result.hits.length === 0)
    return <EmptyState framed icon={<Search size={20} />} title="No match" description="No vector of the collection matches this query." />;
  return (
    <div className="space-y-3" data-search-results="">
      <div className="org-settings-users-table-wrap">
        <table className="org-settings-users-table vector-hits-table" aria-label="Search results">
          <SettingsTableHead table={table} />
          <tbody>
            {table.shown.length === 0 && <SettingsTableNoMatch colSpan={columns.length} noun="results" />}
            {table.paged.pageRows.map((row) => {
              const open = opened.has(row.hit.id);
              return (
                <tr key={row.hit.id} data-hit={row.hit.id}>
                  <td className="text-muted-foreground tabular-nums align-top">{row.rank}</td>
                  {ranked ? (
                    <td className="tabular-nums align-top" data-score="">
                      {formatScore(row.hit.score)}
                    </td>
                  ) : null}
                  <td className="align-top">
                    <div className="vector-hit-title" data-hit-title="">
                      <Marked text={row.title} terms={terms} />
                    </div>
                    {row.title !== row.hit.id ? <div className="vector-id text-muted-foreground">{row.hit.id}</div> : null}
                    {row.text ? (
                      <div
                        className={open ? 'vector-hit-text' : 'vector-hit-preview'}
                        data-hit-preview={open ? undefined : ''}
                        data-hit-text={open ? row.hit.id : undefined}
                        aria-label={open ? FULL_TEXT_HINT : undefined}
                      >
                        <Marked text={row.text} terms={terms} />
                      </div>
                    ) : null}
                    {row.text ? (
                      <button
                        type="button"
                        className="vector-hit-more"
                        onClick={() => toggle(row.hit.id)}
                        aria-expanded={open}
                        title={FULL_TEXT_HINT}
                        data-action="show-text"
                      >
                        {open ? 'Less' : 'More'}
                      </button>
                    ) : null}
                  </td>
                  <td className="align-top">
                    {row.metadata ? (
                      <pre className="vector-hit-json" data-hit-metadata="">
                        {row.metadata}
                      </pre>
                    ) : (
                      <span className="vector-cell vector-cell--empty">—</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <TablePager total={table.shown.length} paged={table.paged} />
    </div>
  );
}

export function VectorSearchPanel({
  api,
  collection,
  draft,
  onDraftChange,
  metadataHint,
  initialSearch = null,
  onSearched,
}: {
  api: VectorsApi;
  /** `text_search`: Semantic possible; `keyword_search`: Keyword offered. */
  collection: Pick<VectorCollection, 'name' | 'text_search' | 'keyword_search'>;
  /** The form, kept by the page across tabs. */
  draft: SearchDraft;
  onDraftChange: (draft: SearchDraft) => void;
  /** Next to the Metadata label (Platform Settings, the store's own word). */
  metadataHint?: string | null;
  /** A search to run on opening (the page's URL). */
  initialSearch?: SearchRun | null;
  /** Each search run, for the page to keep (its URL). */
  onSearched?: (run: SearchRun) => void;
}) {
  const inputId = useId();
  const kId = useId();
  const minId = useId();
  const fieldsId = useId();
  const filtersId = useId();
  const textSearch = !!collection.text_search;
  const keywordSearch = !!collection.keyword_search;
  // Keyword chosen, then unavailable: back to Semantic.
  const mode: TextSearchMode = draft.mode === 'keyword' && !keywordSearch ? 'semantic' : draft.mode;
  const [result, setResult] = useState<VectorSearchResult | null>(null);
  // The text of the results shown: its words are marked in them.
  const [searchedText, setSearchedText] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const controller = useRef<AbortController | null>(null);
  // The last search run (or taken from the URL): the URL echoing it back runs nothing.
  const lastRun = useRef<string | null>(null);

  const run = async (over: Partial<SearchDraft> = {}) => {
    const form = { ...draft, mode, ...over };
    const built = searchQuery(form, { textSearch, keywordSearch });
    if ('error' in built) {
      setProblem(built.error);
      return;
    }
    const searched: SearchRun = { text: form.text.trim(), mode: form.mode };
    lastRun.current = runKey(searched);
    onSearched?.(searched);
    controller.current?.abort();
    const mine = new AbortController();
    controller.current = mine;
    setProblem(null);
    setRunning(true);
    try {
      const found = await api.search(collection.name, built.query, mine.signal);
      if (!mine.signal.aborted) {
        setResult(found);
        setSearchedText(searched.text);
      }
    } catch (failure) {
      if (!mine.signal.aborted) {
        setResult(null);
        setProblem(failure instanceof Error ? failure.message : 'The search failed.');
      }
    } finally {
      if (!mine.signal.aborted) setRunning(false);
    }
  };

  useEffect(() => () => controller.current?.abort(), []);

  // The URL's search: into the form, then run, once per search it names.
  const initialText = initialSearch?.text ?? '';
  const initialMode = initialSearch?.mode ?? 'semantic';
  useEffect(() => {
    if (!initialText) return;
    const wanted: SearchRun = { text: initialText, mode: initialMode === 'keyword' && keywordSearch ? 'keyword' : 'semantic' };
    if (lastRun.current === runKey(wanted)) return;
    lastRun.current = runKey(wanted);
    onDraftChange({ ...draft, text: wanted.text, mode: wanted.mode });
    void run({ text: wanted.text, mode: wanted.mode });
    // Only a new search of the URL runs: not the form's edits.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialText, initialMode, keywordSearch, collection.name]);

  const modes: TabItem<TextSearchMode>[] = [
    { id: 'semantic', label: 'Semantic' },
    ...(keywordSearch ? [{ id: 'keyword' as const, label: 'Keyword' }] : []),
  ];
  const set = (patch: Partial<SearchDraft>) => {
    setProblem(null);
    onDraftChange({ ...draft, ...patch });
  };

  return (
    <div className="vector-collection-panel" data-search-mode={mode}>
      <form
        className="vector-search-form"
        onSubmit={(event) => {
          event.preventDefault();
          void run();
        }}
      >
        {modes.length > 1 ? (
          <Tabs
            items={modes}
            value={mode}
            onChange={(next) => {
              setResult(null);
              set({ mode: next });
              // A text already typed: searched again in the new mode (and the URL follows).
              if (draft.text.trim()) void run({ mode: next });
            }}
            variant="segmented"
            label="Search mode"
            className="w-fit"
          />
        ) : null}
        <div className="vector-search-row">
          <Field label={mode === 'keyword' ? 'Keywords' : 'Text'} htmlFor={inputId} className="vector-search-text">
            <Input
              id={inputId}
              value={draft.text}
              onChange={(event) => set({ text: event.target.value })}
              placeholder={mode === 'keyword' ? 'python acme' : 'Someone who led data projects'}
              data-field="text"
            />
          </Field>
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
          {mode === 'semantic' ? (
            <Field label="Min score" htmlFor={minId}>
              <Input
                id={minId}
                inputMode="decimal"
                className="vector-search-k"
                value={draft.minScore}
                onChange={(event) => set({ minScore: event.target.value })}
                placeholder="0.5"
                data-field="min-score"
              />
            </Field>
          ) : null}
          <Button type="submit" disabled={running} data-action="search">
            {running ? <Spinner size={14} /> : <Search size={14} aria-hidden="true" />}
            Search
          </Button>
        </div>
        <p className="vector-search-hint">
          {mode === 'keyword'
            ? 'Every word, in any case, in the text fields.'
            : "Embedded with the collection's model, then ranked by its distance."}
        </p>
        {mode === 'semantic' && !textSearch ? (
          <p className="text-xs text-muted-foreground" data-text-search="off">
            {TEXT_SEARCH_UNAVAILABLE}
          </p>
        ) : null}
        {mode === 'keyword' ? (
          <details className="vector-search-options" data-keyword-options="">
            <summary>Metadata fields and filters</summary>
            <Field
              label="Text fields"
              htmlFor={fieldsId}
              hint="Metadata keys, comma separated; text when empty."
            >
              <Input
                id={fieldsId}
                value={draft.fields}
                onChange={(event) => set({ fields: event.target.value })}
                placeholder="text, headline"
                spellCheck={false}
                data-field="fields"
              />
            </Field>
            <Field label="Exact filters" htmlFor={filtersId} hint="One a line: metadata key = value.">
              <Textarea
                id={filtersId}
                value={draft.filters}
                onChange={(event) => set({ filters: event.target.value })}
                placeholder="sites = Paris"
                spellCheck={false}
                data-field="filters"
              />
            </Field>
          </details>
        ) : null}
        {problem ? <Notice tone="error">{problem}</Notice> : null}
      </form>
      {result ? <SearchResults result={result} metadataHint={metadataHint} query={searchedText} /> : null}
    </div>
  );
}
