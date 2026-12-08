/**
 * The board's queries that the page sent to the URL (`router.replace`) and that the URL has
 * not given back yet. A navigation builds on the newest of them, not on the URL: two
 * navigations close together (the search's write, then a filter key) both hold, and the second
 * does not undo the first.
 *
 * When the URL changes to one of them, it and the ones before it are done. A URL that is none
 * of them is a change from somewhere else (Back, a link): the page drops them all.
 */
import { boardQueryString, parseBoardQuery, type BoardQuery } from './board-model';

export interface SentQuery {
  query: BoardQuery;
  text: string;
}

/** The query string of a URL's search, as `boardQueryString` writes it. */
export function queryText(search: string): string {
  return boardQueryString(parseBoardQuery(search));
}

/** The query a navigation builds on: the newest one sent, or the URL's. */
export function navigationBase(sent: readonly SentQuery[], url: BoardQuery): BoardQuery {
  return sent.length > 0 ? sent[sent.length - 1].query : url;
}

/** `sent` with `query`, sent now. A query that is already the URL's, with nothing on its way, is not kept. */
export function withSent(sent: readonly SentQuery[], query: BoardQuery, urlText: string): SentQuery[] {
  const text = boardQueryString(query);
  if (sent.length === 0 && text === urlText) return [];
  return [...sent, { query, text }];
}

/** `sent` once the URL's query string is `urlText`. */
export function afterUrlChange(sent: readonly SentQuery[], urlText: string): SentQuery[] {
  const at = sent.findIndex((item) => item.text === urlText);
  return at < 0 ? [] : sent.slice(at + 1);
}
