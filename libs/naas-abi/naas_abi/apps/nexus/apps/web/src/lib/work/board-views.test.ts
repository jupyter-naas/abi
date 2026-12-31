// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import { DEFAULT_BOARD_QUERY, boardQueryString, parseBoardQuery, type BoardQuery } from './board-model';
import { boardViewOptions, menuFilters, queryOfMenu, queryOfView, savedFilters, viewOfQuery, type SavedBoardView } from './board-views';

const VIEWS = boardViewOptions({ board: 'Board', list: 'List', mine: 'Mine', archived: 'Archived' }).defaultViews() as SavedBoardView[];
const query = (search: string): BoardQuery => parseBoardQuery(search);
const tab = (search: string, active = 'board', views = VIEWS) => viewOfQuery(views, active, query(search));

describe('the tab of an address', () => {
  it('opens the tab that an old link names', () => {
    expect(tab('')).toBe('board');
    expect(tab('view=list')).toBe('list');
    expect(tab('mine=1')).toBe('mine');
    expect(tab('view=list&archived=1')).toBe('archived');
    // The task, the project and the search are in no view: they stay from tab to tab.
    expect(tab('view=list&task=7&project=3&q=fix')).toBe('list');
  });

  it('keeps the closest tab for filters no view holds: the address decides what shows', () => {
    expect(tab('needs=1')).toBe('board');
    expect(tab('view=list&mine=1&done=0', 'list')).toBe('list');
    expect(tab('mine=1&needs=1')).toBe('mine');
  });

  it('prefers the open tab between two that show the same', () => {
    const copy = { ...VIEWS[0], id: 'copy', name: 'Mine too' };
    expect(tab('', 'copy', [...VIEWS, copy])).toBe('copy');
    expect(tab('', 'list', [...VIEWS, copy])).toBe('board');
  });

  it('finds a view saved with more filters', () => {
    const saved = { ...VIEWS[0], id: 'reviews', filters: savedFilters(query('needs=1&filter=stage.is.review')) };
    expect(tab('needs=1&filter=stage.is.review', 'board', [...VIEWS, saved])).toBe('reviews');
  });
});

describe('a saved view and the address', () => {
  it('says the same both ways', () => {
    const from = query('view=list&mine=1&needs=1&done=0&archived=1&filter=agent.is_not.Build');
    const back = queryOfView({ type: 'list', filters: savedFilters(from) });
    expect(boardQueryString({ ...DEFAULT_BOARD_QUERY, ...back })).toBe(boardQueryString(from));
  });

  it('shows no archived task on the board', () => {
    expect(queryOfView({ type: 'columns', filters: savedFilters(query('view=list&archived=1')) }).archived).toBe(false);
  });
});

describe('the rows of the Filter menu', () => {
  it('say the same as the address', () => {
    const from = query('project=3&mine=1&filter=stage.is_not.done');
    const rows = menuFilters(from);
    expect(rows.map((row) => `${row.property} ${row.operator} ${row.value}`)).toEqual(['project is 3', 'owner is me', 'stage is_not done']);
    expect(queryOfMenu(rows)).toEqual({ project: 3, mine: true, more: from.more });
  });

  it('keep a second project as a further filter, and leave out a row with no value', () => {
    expect(
      queryOfMenu([
        { property: 'project', operator: 'is', value: '3' },
        { property: 'project', operator: 'is', value: '4' },
        { property: 'stage', operator: 'is', value: '' },
      ]),
    ).toEqual({ project: 3, mine: false, more: [{ property: 'project', operator: 'is', value: '4' }] });
  });
});
