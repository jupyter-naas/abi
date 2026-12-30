'use client';

/**
 * The board's saved views on the shared view bar. The bar reads and writes `api`, whose layout and
 * filters are the page's address (`lib/work/board-views.ts`): a tab, a filter or a layout goes to
 * the address, and into the view open, so the tab opens the same again. A link to the board changes
 * no saved view.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import type { Filter } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsApi } from '@/components/database-view/use-database-views';
import type { BoardQuery, BoardView } from '@/lib/work/board-model';
import {
  boardViewOptions,
  NO_GROUP,
  menuFilterKey,
  menuFilters,
  queryOfMenu,
  queryOfView,
  savedFilters,
  viewOfQuery,
  viewQueryText,
  type BoardViewKey,
  type SavedBoardView,
  type ViewQuery,
} from '@/lib/work/board-views';

export type BoardViewsApi = DatabaseViewsApi<BoardViewKey, BoardView>;

export function useBoardViews(
  workspaceId: string | null,
  query: BoardQuery,
  navigate: (next: Partial<BoardQuery>) => void,
): {
  api: BoardViewsApi;
  view: SavedBoardView;
  /** A filter or a layout the person changes: the address shows it, the view open keeps it. */
  change: (next: Partial<BoardQuery>) => void;
} {
  const t = useTranslations('work.board');
  const tc = useTranslations('common');
  const options = useMemo(
    () => boardViewOptions({ board: t('name'), list: tc('list'), mine: t('mine'), archived: t('archived') }),
    [t, tc],
  );
  const stored = useDatabaseViews(workspaceId, options);
  const { views, hydrated, selectView, updateActiveView } = stored;

  // The tab picked last holds until the address leaves what it was picked for: two views may show the
  // same. `from` is the address before it, while the new one is on its way.
  const [held, setHeld] = useState<{ text: string; from: string | null } | null>(null);
  const text = viewQueryText(query);
  const holds = held !== null && (held.text === text || held.from === text) && views.some((view) => view.id === stored.activeViewId);
  const activeId = holds ? stored.activeViewId : viewOfQuery(views, stored.activeViewId, query);
  const hold = useCallback((target: ViewQuery) => setHeld({ text: viewQueryText(target), from: text }), [text]);
  useEffect(() => {
    if (held?.from != null && held.text === text) setHeld({ text, from: null });
  }, [held, text]);
  useEffect(() => {
    if (hydrated && activeId !== stored.activeViewId) selectView(activeId);
  }, [hydrated, activeId, stored.activeViewId, selectView]);

  // The rows of the Filter menu that have no value yet are in no address: they stay here.
  const [unfinished, setUnfinished] = useState<Filter<BoardViewKey>[]>([]);
  // A row keeps its id once its value is in the address, so its fields keep the focus.
  const rowIds = useRef(new Map<string, string>());
  const filters = useMemo<Filter<BoardViewKey>[]>(
    () => [
      ...menuFilters(query).map((filter) => ({ id: rowIds.current.get(menuFilterKey(filter)) ?? menuFilterKey(filter), ...filter })),
      ...unfinished,
    ],
    // The query's parts, not its object.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [query.project, query.mine, query.more, unfinished],
  );

  const change = useCallback(
    (next: Partial<BoardQuery>) => {
      const target = { ...query, ...next };
      // The archived tasks show in the List only, and another set of tasks closes the one open.
      target.archived = target.view === 'list' && target.archived;
      if (target.archived !== query.archived) target.task = null;
      hold(target);
      updateActiveView({ type: target.view, filters: savedFilters(target) });
      navigate({ ...next, archived: target.archived, task: target.task });
    },
    [query, hold, updateActiveView, navigate],
  );

  const open = useCallback(
    (view: Pick<SavedBoardView, 'type' | 'filters'> | undefined) => {
      if (!view) return;
      const target = queryOfView(view);
      setUnfinished([]);
      hold(target);
      navigate({ ...target, ...(target.archived === query.archived ? {} : { task: null }) });
    },
    [navigate, hold, query.archived],
  );

  const kept = views.find((view) => view.id === activeId) ?? views[0];
  const view = useMemo<SavedBoardView>(() => ({ ...kept, type: query.view, filters, groupBy: kept.groupBy === NO_GROUP ? 'stage' : kept.groupBy }), [kept, query.view, filters]);

  const api = useMemo<BoardViewsApi>(
    () => ({
      ...stored,
      activeView: view,
      activeViewId: view.id,
      selectView: (id) => {
        stored.selectView(id);
        open(views.find((item) => item.id === id));
      },
      // A new view shows every task of the project, in the layout asked for.
      addView: (type, name) => {
        stored.addView(type, name);
        open({ type, filters: [] });
      },
      deleteView: (id) => {
        stored.deleteView(id);
        if (id === view.id) open(views.find((item) => item.id !== id));
      },
      updateActiveView: ({ type, filters: rows, ...rest }) => {
        if (Object.keys(rest).length > 0) stored.updateActiveView(rest);
        const next: Partial<BoardQuery> = {};
        if (type) next.view = type;
        if (rows) {
          for (const row of rows) if (row.value) rowIds.current.set(menuFilterKey(row), row.id);
          setUnfinished(rows.filter((row) => !row.value));
          Object.assign(next, queryOfMenu(rows));
        }
        if (Object.keys(next).length > 0) change(next);
      },
    }),
    [stored, view, views, open, change],
  );

  return { api, view, change };
}
