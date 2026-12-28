'use client';

/**
 * /workspace/<id>/work: the board. Its query (`lib/work/board-model.ts`) says the view
 * (Columns or List), the project, the filters, the search and the task open in the side
 * panel. The filters are remembered for each workspace (local storage): the board opens with
 * them when the URL names none.
 *
 * The tasks are read with `useBoard` and kept up to date by the workspace's changes. A move
 * (a drag, "Move to…", Alt+↑/↓) shows at once and goes back when the route refuses it
 * (`lib/work/moves.ts`). The keys are in `components/work/board/board-keys.ts`; "?" lists them.
 *
 * On a phone, `/work` with no query is the Work list (`workspace-layout.tsx`); with a query it
 * is this page, and a task opens at full size.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Archive, Columns3, Kanban, List, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { Select } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { SearchBox } from '@/components/ui/search-box';
import { Loading } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { useBoard } from '@/components/work/use-board';
import { useSearchText } from '@/components/work/use-search-text';
import { afterUrlChange, navigationBase, queryText, withSent, type SentQuery } from '@/lib/work/sent-queries';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { BoardSidePanel } from '@/components/work/task-panel/board-side-panel';
import { rememberBoardOrder } from '@/lib/work/board-order';
import { workspaceTasks } from '@/lib/work/task-panel';
import { ColumnsView } from '@/components/work/board/columns-view';
import { ListView } from '@/components/work/board/list-view';
import { MoveDialog } from '@/components/work/board/move-dialog';
import { NewTaskDialog, creatableProjects } from '@/components/work/board/new-task-dialog';
import { boardShortcuts, stepColumn, stepIn } from '@/components/work/board/board-keys';
import type { CardInfo } from '@/components/work/board/task-card';
import { isMobileViewport } from '@/hooks/use-is-mobile';
import { errorMessage } from '@/lib/work/api';
import {
  BOARD_VIEWS,
  boardColumns,
  columnKeyOf,
  columnOf,
  crossesGate,
  filterTasks,
  isFinalStage,
  listRows,
  needsYou,
  parseBoardQuery,
  queryToRemember,
  rememberedKey,
  rowOrder,
  shownWorkflows,
  stepInColumn,
  taskActions,
  withRemembered,
  workflowIndex,
  workflowOfTask,
  type BoardQuery,
} from '@/lib/work/board-model';
import { addMove, applyPending, planMove, runMove, settleMove, type PendingMoves } from '@/lib/work/moves';
import { may, type Task, type TaskState } from '@/lib/work/types';
import { workPath, workTaskPath } from './lib/work-route';
import './work.css';
import '@/components/work/board/board.css';

const NO_PENDING: PendingMoves = new Map();

function readStored(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function store(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // A browser that keeps nothing: the URL still holds the filters.
  }
}

export default function WorkBoardRoute() {
  const t = useTranslations('work.board');
  const tCommon = useTranslations('common');
  const router = useRouter();
  const params = useSearchParams();
  const search = params?.toString() ?? '';
  const query = useMemo(() => parseBoardQuery(search), [search]);
  const shared = useWorkspaceWork();
  const board = useBoard(shared, { projectId: query.project, archived: query.archived });
  // The work service names a task's owner by the caller's IAM principal, not the Nexus user id.
  const me = board.you;
  const workspaceId = shared?.workspaceId ?? null;
  const api = shared?.api ?? null;
  const searchBox = useRef<HTMLInputElement>(null);

  // -- the URL ----------------------------------------------------------------------------

  // The queries sent that the URL has not given back yet: a navigation builds on the newest
  // (`lib/work/sent-queries.ts`), so the search's write and a filter key close together both hold.
  const sent = useRef<SentQuery[]>([]);
  const urlText = useMemo(() => queryText(search), [search]);
  useEffect(() => {
    sent.current = afterUrlChange(sent.current, urlText);
  }, [urlText]);

  const navigate = useCallback(
    (next: Partial<BoardQuery>) => {
      if (!workspaceId) return;
      const target = { ...navigationBase(sent.current, query), ...next };
      sent.current = withSent(sent.current, target, urlText);
      router.replace(workPath(workspaceId, target), { scroll: false });
    },
    [router, workspaceId, query, urlText],
  );

  // The filters remembered for the workspace: restored once when the URL names none, then kept.
  const restored = useRef<string | null>(null);
  const skipStore = useRef(false);
  useEffect(() => {
    if (!workspaceId || restored.current === workspaceId) return;
    restored.current = workspaceId;
    // A phone opens the Work list at `/work`: it never jumps to a board it did not ask for.
    if (isMobileViewport()) return;
    const next = withRemembered(search, readStored(rememberedKey(workspaceId)));
    if (next) {
      skipStore.current = true;
      router.replace(workPath(workspaceId, next), { scroll: false });
    }
    // Once per workspace, from the URL it opened with.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceId]);
  useEffect(() => {
    if (!workspaceId || restored.current !== workspaceId) return;
    if (skipStore.current) {
      skipStore.current = false;
      return;
    }
    store(rememberedKey(workspaceId), queryToRemember(query));
    // The query's text, not its object.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceId, search]);

  // -- what shows -------------------------------------------------------------------------

  const [pending, setPending] = useState<PendingMoves>(NO_PENDING);
  const tasks = useMemo(() => applyPending(board.tasks, pending), [board.tasks, pending]);
  const tasksNow = useRef(tasks);
  tasksNow.current = tasks;

  const projects = useMemo(() => shared?.projects ?? [], [shared?.projects]);
  const index = useMemo(() => workflowIndex(shared?.workflows ?? []), [shared?.workflows]);
  const projectById = useMemo(() => new Map(projects.map((p) => [p.id, p])), [projects]);
  const workflowOf = useCallback((task: Task) => workflowOfTask(task, index, projectById), [index, projectById]);
  const actionsOf = useCallback((task: Task) => taskActions(task, board.allowed), [board.allowed]);
  const factsOf = useCallback(
    (task: Task) => ({ state: board.states.get(task.id) ?? null, allowed: actionsOf(task), waiting: board.waiting }),
    [board.states, board.waiting, actionsOf],
  );

  // The field keeps what is typed; the URL's `q` follows after a pause (`useSearchText`).
  const [searchText, setSearchText] = useSearchText(query.q, (q) => navigate({ q }));
  const shown = useMemo(
    () => filterTasks(tasks.values(), { ...query, q: searchText }, { me, workflowOf, factsOf }),
    // The query's parts, not its object; the search as typed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [tasks, me, workflowOf, factsOf, query.project, query.mine, query.needs, query.hideDone, query.archived, searchText],
  );
  const columns = useMemo(
    () => boardColumns(shown, shownWorkflows(shown, projects, query.project, index, workflowOf), workflowOf),
    [shown, projects, query.project, index, workflowOf],
  );
  const [folded, setFolded] = useState<ReadonlySet<number>>(new Set());
  const rows = useMemo(() => (query.view === 'list' ? listRows(columns, folded) : []), [query.view, columns, folded]);
  const columnLabel = useMemo(() => new Map(columns.map((c) => [c.key, c.label])), [columns]);

  // Each card's info, kept while its task, its state and its reason stay the same: a card
  // redraws only when what it shows changed.
  const multiProject = query.project === null && projects.length > 1;
  const infoCache = useRef(new Map<number, { info: CardInfo; state: TaskState | null }>());
  const infos = useMemo(() => {
    const next = new Map<number, { info: CardInfo; state: TaskState | null }>();
    for (const task of shown) {
      const workflow = workflowOf(task);
      const state = board.states.get(task.id) ?? null;
      const needs = needsYou(task, workflow?.definition, factsOf(task));
      const project = multiProject ? (projectById.get(task.project_id)?.name ?? t('projectNumber', { id: task.project_id })) : null;
      const stage = columnLabel.get(columnKeyOf(task, workflow)) ?? task.stage;
      const kept = infoCache.current.get(task.id);
      const same =
        kept &&
        kept.info.task === task &&
        kept.state === state &&
        kept.info.needs?.text === needs?.text &&
        kept.info.project === project &&
        kept.info.stage === stage &&
        kept.info.definition === (workflow?.definition ?? null);
      next.set(task.id, same ? kept : { info: { task, project, stage, definition: workflow?.definition ?? null, state, needs }, state });
    }
    infoCache.current = next;
    return next;
  }, [shown, workflowOf, board.states, factsOf, multiProject, projectById, columnLabel]);
  const infoOf = useCallback(
    (task: Task): CardInfo =>
      infos.get(task.id)?.info ?? {
        task,
        project: null,
        stage: task.stage,
        definition: workflowOf(task)?.definition ?? null,
        state: board.states.get(task.id) ?? null,
        needs: null,
      },
    [infos, workflowOf, board.states],
  );

  // -- selection --------------------------------------------------------------------------

  const [selected, setSelected] = useState<number | null>(null);
  const [focusSeq, setFocusSeq] = useState(0);
  const [lifted, setLifted] = useState(false);
  const selectedTask = selected !== null ? (tasks.get(selected) ?? null) : null;
  const pick = useCallback((id: number | null) => {
    setSelected(id);
    if (id !== null) setFocusSeq((n) => n + 1);
  }, []);

  // The Columns view focuses the selected card after a key moved the selection.
  useEffect(() => {
    if (query.view !== 'columns' || selected === null || focusSeq === 0) return;
    const card = document.querySelector<HTMLElement>(`[data-work-card][data-task-id="${selected}"]`);
    card?.focus({ preventScroll: true });
    card?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    // A key press, not each new read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusSeq]);

  // -- moves ------------------------------------------------------------------------------

  const seq = useRef(0);
  const move = useCallback(
    (task: Task, stage: string, before: number | null) => {
      if (!api) return;
      const actions = actionsOf(task);
      const definition = workflowOf(task)?.definition ?? null;
      if (!may(actions, 'MoveTask')) {
        toast.error(t('mayNotMove', { id: task.id }));
        return;
      }
      if (crossesGate(definition, task.stage, stage) && !may(actions, 'ApproveStage')) {
        const label = columnOf(definition, stage)?.label ?? stage;
        toast.error(t('notMoved', { id: task.id }), t('approvesStage', { label }));
        return;
      }
      const plan = planMove(tasksNow.current, task.id, stage, before, ++seq.current);
      if (!plan) return;
      void runMove(
        {
          api,
          show: (m) => setPending((p) => addMove(p, m)),
          settle: (m) => setPending((p) => settleMove(p, m.taskId, m.seq)),
          apply: board.apply,
          refuse: (refusal) => toast.error(refusal.title, refusal.detail),
          definitionOf: (t) => workflowOf(t)?.definition ?? null,
        },
        task,
        plan,
      );
    },
    [api, actionsOf, workflowOf, board.apply],
  );
  const refuseDrop = useCallback((reason: string) => toast.error(t('notTaken'), reason), []);
  const canMove = useCallback((task: Task) => may(actionsOf(task), 'MoveTask'), [actionsOf]);

  // -- dialogs ----------------------------------------------------------------------------

  const creatable = useMemo(() => creatableProjects(projects), [projects]);
  const [newTask, setNewTask] = useState(false);
  const [moveFor, setMoveFor] = useState<number | null>(null);
  const [archiveFor, setArchiveFor] = useState<number | null>(null);
  const [archiving, setArchiving] = useState(false);

  // The section's "New task" (`new=1`): the dialog opens, and `new` leaves the URL.
  useEffect(() => {
    if (!query.newTask) return;
    setNewTask(true);
    navigate({ newTask: false });
  }, [query.newTask, navigate]);

  const openTask = useCallback(
    (id: number) => {
      if (!workspaceId) return;
      navigate({ task: id });
    },
    [workspaceId, navigate],
  );

  const archive = async () => {
    const task = archiveFor !== null ? tasks.get(archiveFor) : null;
    if (!api || !task) return;
    setArchiving(true);
    try {
      board.apply([await api.archiveTask(task.id)]);
      toast.success(`#${task.id} archived`);
      setArchiveFor(null);
      if (selected === task.id) setSelected(null);
    } catch (err) {
      toast.error(t('notArchived', { id: task.id }), errorMessage(err));
    } finally {
      setArchiving(false);
    }
  };

  // -- keys -------------------------------------------------------------------------------

  const columnIds = useMemo(() => columns.map((c) => c.tasks.map((t) => t.id)), [columns]);
  const order = useMemo(() => (query.view === 'list' ? rowOrder(rows) : []), [query.view, rows]);
  // The board's visible order: the task panel's `[` and `]` (here and at full size).
  const panelOrder = useMemo(() => (query.view === 'list' ? order : columnIds.flat()), [query.view, order, columnIds]);
  useEffect(() => {
    if (workspaceId && !board.loading) rememberBoardOrder(workspaceId, panelOrder);
  }, [board.loading, panelOrder, workspaceId]);
  const keys = boardShortcuts(
    {
      step: (delta) => {
        if (query.view === 'list') return pick(stepIn(order, selected, delta));
        const ids = columnIds.find((list) => selected !== null && list.includes(selected));
        pick(ids ? stepIn(ids, selected, delta) : stepColumn(columnIds, null, 1));
      },
      column: (delta) => pick(stepColumn(columnIds, selected, delta)),
      open: () => selected !== null && openTask(selected),
      openFull: () => selected !== null && workspaceId && router.push(workTaskPath(workspaceId, selected)),
      newTask: creatable.length > 0 ? () => setNewTask(true) : null,
      move: () => {
        if (!selectedTask) return;
        if (!may(actionsOf(selectedTask), 'MoveTask')) return void toast.error(t('mayNotMove', { id: selectedTask.id }));
        setMoveFor(selectedTask.id);
      },
      rank: (delta) => {
        if (!selectedTask) return;
        const column = columns.find((c) => c.tasks.some((t) => t.id === selectedTask.id));
        if (!column || column.final) return;
        const step = stepInColumn(column.tasks, selectedTask.id, delta);
        if (step) move(selectedTask, selectedTask.stage, step.before);
      },
      search: () => searchBox.current?.focus(),
      toggleNeeds: () => navigate({ needs: !query.needs }),
      toggleDone: () => navigate({ hideDone: !query.hideDone }),
      nextView: () => navigate({ view: BOARD_VIEWS[(BOARD_VIEWS.indexOf(query.view) + 1) % BOARD_VIEWS.length] }),
      archive: () => {
        if (!selectedTask || selectedTask.archived_at !== null) return;
        if (!isFinalStage(workflowOf(selectedTask)?.definition, selectedTask.stage)) {
          return void toast.error(t('notFinal', { id: selectedTask.id }), t('notFinalDetail'));
        }
        if (!may(actionsOf(selectedTask), 'ArchiveTask')) return void toast.error(t('mayNotArchive', { id: selectedTask.id }));
        setArchiveFor(selectedTask.id);
      },
      fold: () => {
        if (!selectedTask) return;
        const parent = rows.some((r) => r.kind === 'task' && r.task.id === selectedTask.id && r.children > 0)
          ? selectedTask.id
          : selectedTask.parent_id;
        if (parent === null) return;
        setFolded((kept) => {
          const next = new Set(kept);
          if (next.has(parent)) next.delete(parent);
          else next.add(parent);
          return next;
        });
        if (parent !== selectedTask.id) pick(parent);
      },
      escape: () => {
        if (query.task !== null) navigate({ task: null });
        else if (selected !== null) {
          setSelected(null);
          (document.activeElement as HTMLElement | null)?.blur?.();
        } else if (searchText) setSearchText('');
      },
    },
    query.view,
  );
  // While a card is lifted, the arrows and Space are the drag's.
  useShortcuts(lifted ? [] : keys);

  // -- the page ---------------------------------------------------------------------------

  const project = query.project !== null ? (projectById.get(query.project) ?? null) : null;
  const title = project?.name ?? t('allProjects');
  if (!shared || !workspaceId) return null;

  const moveTask = moveFor !== null ? (tasks.get(moveFor) ?? null) : null;
  const archiveTask = archiveFor !== null ? (tasks.get(archiveFor) ?? null) : null;
  const viewProps = {
    infoOf,
    workflowOf,
    selected,
    canMove,
    onSelect: setSelected,
    onOpen: openTask,
    onMove: move,
    onRefuse: refuseDrop,
    onLift: setLifted,
  };

  return (
    <div className="work-page" data-testid="work-board">
      <Header title={t('title')} subtitle={title} />
      <div className="work-board-bar" role="toolbar" aria-label={t('filters')}>
        <SearchBox
          ref={searchBox}
          size="sm"
          className="work-board-search"
          value={searchText}
          onChange={setSearchText}
          placeholder={t('search')}
          onKeyDown={(event) => {
            if (event.key === 'Escape' && !searchText) searchBox.current?.blur();
          }}
        />
        <Select
          className="work-board-project"
          aria-label={t('project')}
          value={query.project ?? ''}
          onChange={(event) => navigate({ project: Number(event.target.value) || null })}
        >
          <option value="">{t('allProjects')}</option>
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
        <Button variant="secondary" size="sm" aria-pressed={query.mine} data-on={query.mine || undefined} onClick={() => navigate({ mine: !query.mine })}>
          {t('mine')}
        </Button>
        <Button variant="secondary" size="sm" aria-pressed={query.needs} data-on={query.needs || undefined} title={t('needsYouKey')} onClick={() => navigate({ needs: !query.needs })}>
          {t('needsYou')}
        </Button>
        <Button variant="secondary" size="sm" aria-pressed={query.hideDone} data-on={query.hideDone || undefined} title={t('hideDoneKey')} onClick={() => navigate({ hideDone: !query.hideDone })}>
          {t('hideDone')}
        </Button>
        {query.view === 'list' && (
          <Button variant="secondary" size="sm" aria-pressed={query.archived} data-on={query.archived || undefined} onClick={() => navigate({ archived: !query.archived, task: null })}>
            <Archive size={14} aria-hidden="true" />
            {t('archived')}
          </Button>
        )}
        <div className="work-board-bar-end">
          <div className="work-board-views" role="group" aria-label={t('viewKey')}>
            <Button variant="ghost" size="sm" aria-pressed={query.view === 'columns'} data-on={query.view === 'columns' || undefined} onClick={() => navigate({ view: 'columns', archived: false })}>
              <Columns3 size={14} aria-hidden="true" />
              {tCommon('columns')}
            </Button>
            <Button variant="ghost" size="sm" aria-pressed={query.view === 'list'} data-on={query.view === 'list' || undefined} onClick={() => navigate({ view: 'list' })}>
              <List size={14} aria-hidden="true" />
              {tCommon('list')}
            </Button>
          </div>
          {creatable.length > 0 && (
            <Button size="sm" onClick={() => setNewTask(true)} title={t('newTaskKey')} data-testid="work-new-task">
              <Plus size={14} aria-hidden="true" />
              {t('newTask')}
            </Button>
          )}
        </div>
      </div>

      <div className="work-board-main">
        <div className="work-board-view">
          {board.error && <Notice tone="error" className="work-board-notice">{board.error}</Notice>}
          {board.loading && !board.error && <Loading label={t('loading')} />}
          {!board.loading && !board.error && shown.length === 0 && (
            <EmptyState
              framed
              className="work-board-empty"
              icon={<Kanban size={28} aria-hidden="true" />}
              title={query.archived ? t('noArchived') : board.tasks.size === 0 ? t('empty') : t('noMatch')}
              description={!query.archived && board.tasks.size === 0 ? t('emptyHint') : undefined}
              action={
                !query.archived && board.tasks.size === 0 && creatable.length > 0 ? (
                  <Button size="sm" onClick={() => setNewTask(true)}>
                    <Plus size={14} aria-hidden="true" />
                    {t('newTask')}
                  </Button>
                ) : undefined
              }
            />
          )}
          {!board.loading && shown.length > 0 &&
            (query.view === 'list' ? (
              <ListView
                {...viewProps}
                columns={columns}
                rows={rows}
                focusSeq={focusSeq}
                onFold={(id) =>
                  setFolded((kept) => {
                    const next = new Set(kept);
                    if (next.has(id)) next.delete(id);
                    else next.add(id);
                    return next;
                  })
                }
              />
            ) : (
              <ColumnsView {...viewProps} columns={columns} />
            ))}
        </div>
        <BoardSidePanel order={panelOrder} tasks={workspaceTasks(tasks, query)} />
      </div>

      {newTask && api && (
        <NewTaskDialog
          api={api}
          projects={creatable}
          project={query.project}
          onClose={() => setNewTask(false)}
          onCreated={(task) => {
            setNewTask(false);
            board.apply([task]);
            pick(task.id);
            const where = columnOf(workflowOf(task)?.definition, task.stage)?.label ?? task.stage;
            toast.success(t('created', { id: task.id }), t('itIsIn', { where }));
          }}
        />
      )}
      {moveTask && (
        <MoveDialog
          task={moveTask}
          definition={workflowOf(moveTask)?.definition ?? null}
          allowed={actionsOf(moveTask)}
          onClose={() => setMoveFor(null)}
          onMove={(stage) => {
            setMoveFor(null);
            move(moveTask, stage, null);
          }}
        />
      )}
      <ConfirmDialog
        open={archiveTask !== null}
        title={archiveTask ? t('archiveTitle', { id: archiveTask.id }) : tCommon('archive')}
        description={archiveTask ? t('archiveDetail', { title: archiveTask.title }) : undefined}
        confirmLabel={tCommon('archive')}
        destructive={false}
        busy={archiving}
        onConfirm={() => void archive()}
        onCancel={() => setArchiveFor(null)}
      />
    </div>
  );
}
