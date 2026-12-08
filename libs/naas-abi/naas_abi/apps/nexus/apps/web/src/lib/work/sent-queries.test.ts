import { describe, expect, it } from 'vitest';

import { boardQueryString, parseBoardQuery } from './board-model';
import { afterUrlChange, navigationBase, queryText, withSent } from './sent-queries';

const url = (search: string) => parseBoardQuery(search);

describe('the queries sent to the URL', () => {
  it('builds a filter key on the search that waits for the URL, and keeps both', () => {
    // The URL is `q=lay` (an older write). The search sends `q=layout`, then `d` hides Done.
    const now = url('q=lay');
    let sent = withSent([], { ...navigationBase([], now), q: 'layout' }, queryText('q=lay'));
    const next = { ...navigationBase(sent, now), hideDone: true };
    sent = withSent(sent, next, queryText('q=lay'));
    expect(boardQueryString(next)).toBe(boardQueryString(url('q=layout&done=0')));

    // The URL gives back the first, then the second: then nothing waits.
    sent = afterUrlChange(sent, queryText('q=layout'));
    expect(navigationBase(sent, url('q=layout')).hideDone).toBe(true);
    sent = afterUrlChange(sent, queryText(boardQueryString(next)));
    expect(sent).toEqual([]);
  });

  it('drops what waits when the URL changes from somewhere else', () => {
    const sent = withSent([], { ...url(''), q: 'layout' }, '');
    expect(afterUrlChange(sent, queryText('q=pricing'))).toEqual([]);
    expect(navigationBase(afterUrlChange(sent, queryText('q=pricing')), url('q=pricing')).q).toBe('pricing');
  });

  it('keeps nothing for a query that is already the URL', () => {
    expect(withSent([], url('q=a'), queryText('q=a'))).toEqual([]);
  });
});
