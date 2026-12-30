/**
 * The board on the shared view bar (`components/database-view`): its properties, its saved views
 * (Board, List, Mine and Archived to start with), and how a view's filters and the page's address
 * say the same thing. Pure; `components/work/board/use-board-views.ts` ties it to the page.
 *
 * The address is what shows: it holds the view and every filter. A saved view is a name for such an
 * address, with what hides no task beside it: the order, the groups and the fields of a card. The
 * project and the search are in no view: they stay from one tab to the next.
 */
import type { Filter, ViewConfig } from '@/components/database-view/model';
import type { DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import {
  MORE_FILTER_PROPERTIES,
  OWNER_ME,
  type BoardQuery,
  type BoardView,
  type MoreFilter,
  type MoreFilterProperty,
} from './board-model';

/** What a card can show of a task, and what the board sorts and groups by. */
export const BOARD_PROPERTIES = ['title', 'project', 'stage', 'state', 'subtasks', 'updated', 'created', 'owner', 'agent'] as const;
export type BoardProperty = (typeof BOARD_PROPERTIES)[number];

/** The property that groups nothing: a task with two agents would be in two groups. A view kept with it shows the stages. */
export const NO_GROUP: BoardProperty = 'agent';

/** Filters a view keeps that are a switch of the bar or a tab, not a row of the Filter menu. */
const SWITCHES = ['mine', 'needs', 'hide_done', 'archived'] as const;
type Switch = (typeof SWITCHES)[number];

export type BoardViewKey = BoardProperty | Switch;
export type SavedBoardView = ViewConfig<BoardViewKey, BoardView>;

/** The fields a card shows before the person changes them. */
export const DEFAULT_FIELDS: readonly BoardProperty[] = ['project', 'stage', 'state', 'subtasks', 'updated'];

export interface BoardViewNames {
  board: string;
  list: string;
  mine: string;
  archived: string;
}

function on(property: Switch): Filter<BoardViewKey> {
  return { id: property, property, operator: 'is', value: '1' };
}

export function boardViewOptions(names: BoardViewNames): DatabaseViewsOptions<BoardViewKey, BoardView> {
  const createView = (type: BoardView, name: string): Omit<SavedBoardView, 'id'> => ({
    name,
    type,
    visible: [...DEFAULT_FIELDS],
    filters: [],
    sort: null,
    groupBy: 'stage',
  });
  return {
    storagePrefix: 'nexus.work.views',
    viewTypeLabels: { columns: names.board, list: names.list },
    propertyKeys: [...BOARD_PROPERTIES, ...SWITCHES],
    titleKey: 'title',
    createView,
    defaultViews: () => [
      { ...createView('columns', names.board), id: 'board' },
      { ...createView('list', names.list), id: 'list' },
      { ...createView('columns', names.mine), id: 'mine', filters: [on('mine')] },
      { ...createView('list', names.archived), id: 'archived', filters: [on('archived')] },
    ],
  };
}

// -- a view and the address ----------------------------------------------------------------

/** The part of the address a view keeps. */
export type ViewQuery = Pick<BoardQuery, 'view' | 'mine' | 'needs' | 'hideDone' | 'archived' | 'more'>;

const moreKey = (filter: MoreFilter) => `${filter.property}.${filter.operator}.${filter.value}`;

function isMore(property: string): property is MoreFilterProperty {
  return (MORE_FILTER_PROPERTIES as readonly string[]).includes(property);
}

/** The filters a view keeps of the address. */
export function savedFilters(query: ViewQuery): Filter<BoardViewKey>[] {
  return [
    ...(query.mine ? [on('mine')] : []),
    ...(query.needs ? [on('needs')] : []),
    ...(query.hideDone ? [on('hide_done')] : []),
    ...(query.archived ? [on('archived')] : []),
    ...query.more.map((filter) => ({ id: moreKey(filter), ...filter })),
  ];
}

/** What a saved view shows. */
export function queryOfView(view: Pick<SavedBoardView, 'type' | 'filters'>): ViewQuery {
  const has = (property: Switch) => view.filters.some((filter) => filter.property === property);
  return {
    view: view.type,
    mine: has('mine'),
    needs: has('needs'),
    hideDone: has('hide_done'),
    archived: view.type === 'list' && has('archived'),
    more: view.filters.flatMap((filter) =>
      isMore(filter.property) && filter.value && (filter.operator === 'is' || filter.operator === 'is_not')
        ? [{ property: filter.property, operator: filter.operator, value: filter.value }]
        : [],
    ),
  };
}

/** Two addresses with the same text show the same view. */
export function viewQueryText(query: ViewQuery): string {
  return [
    query.view,
    ...savedFilters(query)
      .map((filter) => filter.id)
      .sort(),
  ].join('|');
}

/**
 * The tab of the address: the view open last when it is the one, else the first that shows exactly
 * this, else the first with the same layout, Mine and Archived, else the same layout.
 */
export function viewOfQuery(views: readonly SavedBoardView[], active: string, query: ViewQuery): string {
  const text = viewQueryText(query);
  const ordered = [...views.filter((view) => view.id === active), ...views.filter((view) => view.id !== active)];
  const near = (view: SavedBoardView) => {
    const own = queryOfView(view);
    return own.view === query.view && own.mine === query.mine && own.archived === query.archived;
  };
  return (
    ordered.find((view) => viewQueryText(queryOfView(view)) === text) ??
    ordered.find(near) ??
    ordered.find((view) => view.type === query.view) ??
    ordered[0]
  ).id;
}

// -- the rows of the Filter menu -------------------------------------------------------------

/** The Filter menu's rows of the address: the project, "Owner is me", and the further ones. */
export function menuFilters(query: Pick<BoardQuery, 'project' | 'mine' | 'more'>): MoreFilter[] {
  return [
    ...(query.project !== null ? [{ property: 'project', operator: 'is', value: String(query.project) } as const] : []),
    ...(query.mine ? [{ property: 'owner', operator: 'is', value: OWNER_ME } as const] : []),
    ...query.more,
  ];
}

export function menuFilterKey(filter: Pick<Filter<string>, 'property' | 'operator' | 'value'>): string {
  return `${filter.property}.${filter.operator}.${filter.value}`;
}

/** The address of the Filter menu's rows; a row with no value yet says nothing. */
export function queryOfMenu(rows: readonly Pick<Filter<BoardViewKey>, 'property' | 'operator' | 'value'>[]): Pick<BoardQuery, 'project' | 'mine' | 'more'> {
  const next: { project: number | null; mine: boolean; more: MoreFilter[] } = { project: null, mine: false, more: [] };
  for (const { property, operator, value } of rows) {
    if (!value || !isMore(property) || (operator !== 'is' && operator !== 'is_not')) continue;
    if (property === 'project' && operator === 'is' && next.project === null && Number(value) > 0) next.project = Number(value);
    else if (property === 'owner' && operator === 'is') next.mine = true;
    else if (!next.more.some((filter) => moreKey(filter) === `${property}.${operator}.${value}`)) next.more.push({ property, operator, value });
  }
  return next;
}
