'use client';

/**
 * /workspace/<id>/work: the board. Its query (`lib/work/board-model.ts`) says the view
 * (Columns or List), the project, the filters, the search and the task open in the side
 * panel. The filters are remembered for each workspace (local storage): the board opens with
 * them when the URL names none. The bar is the platform's view bar; its saved views (Board, List,
 * Mine, Archived and the person's own) are names for such a query (`lib/work/board-views.ts`).
 *
 * The tasks are read with `useBoard` and kept up to date by the workspace's changes. A move
 * (a drag, "Move to…", Alt+↑/↓) shows at once and goes back when the route refuses it
 * (`lib/work/moves.ts`). The keys are in `components/work/board/board-keys.ts`; "?" lists them.
 *
 * On a phone, `/work` with no query is the Work list (`workspace-layout.tsx`); with a query it
 * is this page: the tasks that need the person first (`phone-board.tsx`), and a task at full size.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { ChevronDown, Columns3, Kanban, List, Plus, Settings } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { createSchema, type DatabaseSchema, type RecordGroup } from '@/components/database-view/model';
import { useGroupLabel } from '@/components/database-view/views';
import { ViewBar } from '@/components/database-view/view-bar';
import { Header } from '@/components/shell/header';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Menu } from '@/components/ui/menu';
import { LoadError } from '@/components/ui/notice';
import { toast } from '@/components/ui/toast';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { useBoard } from '@/components/work/use-board';
import { useSearchText } from '@/components/work/use-search-text';
import { afterUrlChange, navigationBase, queryText, withSent, type SentQuery } from '@/lib/work/sent-queries';
import { replaceQuery } from '@/lib/router-navigation';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { BoardSidePanel } from '@/components/work/task-panel/board-side-panel';
import { rememberBoardOrder } from '@/lib/work/board-order';
import { workspaceTasks } from '@/lib/work/task-panel';
import { ArchiveDialog } from '@/components/work/board/archive-dialog';
import { BoardSkeleton } from '@/components/work/board/board-skeleton';
import { ColumnsView } from '@/components/work/board/columns-view';
import { PhoneBoard } from '@/components/work/board/phone-board';
import { useBoardViews } from '@/components/work/board/use-board-views';
import { ListView } from '@/components/work/board/list-view';
import { MoveDialog } from '@/components/work/board/move-dialog';
import { NewTaskDialog, creatableProjects, startStage } from '@/components/work/board/new-task-dialog';
import { boardShortcuts, stepColumn, stepIn } from '@/components/work/board/board-keys';
import type { CardInfo, CardLook } from '@/components/work/board/task-card';
import { isMobileViewport, useIsMobile } from '@/hooks/use-is-mobile';
import { shortDate } from '@/i18n/format';
import { errorMessage } from '@/lib/work/api';
import { BOARD_PROPERTIES, NO_GROUP, type BoardProperty, type BoardViewKey } from '@/lib/work/board-views';
import {
  BOARD_VIEWS,
  agentLabel,
  boardColumns,
  columnKeyOf,
  columnOf,
  countedSubtasks,
  moveLacks,
  filterTasks,
  isFinalStage,
  listRows,
  needsYou,
  OWNER_ME,
  parseBoardQuery,
  plainColumns,
  queryToRemember,
  rememberedKey,
  rowOrder,
  runsHere,
  shownWorkflows,
  stageAt,
  stepInColumn,
  TASK_SIGNS,
  taskActions,
  taskLine,
  withRemembered,
  workflowIndex,
  workflowOfTask,
  type BoardColumn,
  type BoardQuery,
  type NeedsYou,
  type TaskLine,
  type TaskSign,
} from '@/lib/work/board-model';
import { addMove, applyPending, planMove, runMove, settleMove, type PendingMoves } from '@/lib/work/moves';
import { may, type Project, type Task } from '@/lib/work/types';
import { workPath, workProjectPath, workTaskPath } from './lib/work-route';
import './work.css';
import '@/components/work/board/board.css';

const NO_PENDING: PendingMoves = new Map();
const NO_FAMILY: readonly TaskSign[] = [];

/** What the board says of a task, kept while nothing of it changes, so its card draws once. */
interface TaskView {
  needs: NeedsYou | null;
  line: TaskLine;
}

const sameLine = (a: TaskLine, b: TaskLine) => a.sign === b.sign && a.text === b.text && a.title === b.title;

/** `set` with the value in, or out when it was in. */
function toggled<T>(set: ReadonlySet<T>, value: T): Set<T> {
  const next = new Set(set);
  if (!next.delete(value)) next.add(value);
  return next;
}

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
  const tCard = useTranslations('work.card');
  const tCommon = useTranslations('common');
  const signs = useTranslations('ui.stateSign');
  const groupLabel = useGroupLabel();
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
  const [searchFocus, setSearchFocus] = useState(0);
  const phone = useIsMobile();
  const format = useFormatter();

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
      replaceQuery(router, workPath(workspaceId, target));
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
      replaceQuery(router, workPath(workspaceId, next));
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
  // A task's project gives its workflow, and the workflows order the columns: until both are read (or
  // can't be), the board has no columns to show.
  const workflowsRead =
    shared != null &&
    (shared.projects !== null || shared.projectsError !== null) &&
    (shared.workflows !== null || shared.workflowsError !== null);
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
  const { api: views, view, change } = useBoardViews(workspaceId, query, navigate);

  // What each task of the board needs and says, shown or not: a card shows the signs of its subtasks.
  const viewCache = useRef(new Map<number, TaskView>());
  const taskViews = useMemo(() => {
    const next = new Map<number, TaskView>();
    for (const task of tasks.values()) {
      const definition = workflowOf(task)?.definition;
      const facts = factsOf(task);
      const needs = needsYou(task, definition, facts);
      const line = taskLine(task, definition, facts.state, needs);
      const kept = viewCache.current.get(task.id);
      next.set(task.id, kept && kept.needs?.kind === needs?.kind && sameLine(kept.line, line) ? kept : { needs, line });
    }
    viewCache.current = next;
    return next;
    // `t`: the lines are words, so another language makes them again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tasks, workflowOf, factsOf, t]);
  const needCount = useMemo(
    () =>
      [...tasks.values()].filter(
        (task) => task.archived_at === null && (query.project === null || task.project_id === query.project) && taskViews.get(task.id)?.needs,
      ).length,
    [tasks, taskViews, query.project],
  );

  const shown = useMemo(
    () => filterTasks(tasks.values(), { ...query, q: searchText }, { me, workflowOf, factsOf }),
    // The query's parts, not its object; the search as typed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [tasks, me, workflowOf, factsOf, query.project, query.mine, query.needs, query.hideDone, query.archived, query.more, searchText],
  );
  const stages = useMemo(
    () => boardColumns(shown, shownWorkflows(shown, projects, query.project, index, workflowOf), workflowOf),
    [shown, projects, query.project, index, workflowOf],
  );
  const stageLabel = useMemo(() => new Map(stages.map((c) => [c.key, c.label])), [stages]);
  const projectName = useCallback(
    (task: Task) => projectById.get(task.project_id)?.name ?? t('projectNumber', { id: task.project_id }),
    [projectById, t],
  );
  const stageOf = useCallback(
    (task: Task) => stageLabel.get(columnKeyOf(task, workflowOf(task))) ?? task.stage,
    [stageLabel, workflowOf],
  );

  // The bar's properties: what the board sorts and groups by, and what a card can show.
  const schema = useMemo(
    () =>
      createSchema<Task, BoardProperty>([
        { key: 'title', label: tCommon('title'), type: 'title', values: (task) => [task.title] },
        { key: 'project', label: t('project'), type: 'select', values: (task) => [projectName(task)] },
        {
          key: 'stage',
          label: t('fields.stage'),
          type: 'select',
          values: (task) => [stageOf(task)],
          options: stages.map((column) => column.label),
          sortValue: (task) => String(stageAt(workflowOf(task)?.definition, task.stage)?.at ?? 99).padStart(2, '0'),
        },
        {
          key: 'state',
          label: tCommon('status'),
          type: 'select',
          options: TASK_SIGNS.map((sign) => signs(sign)),
          values: (task) => [signs(taskViews.get(task.id)?.line.sign ?? 'wait')],
        },
        {
          key: 'subtasks',
          label: t('fields.subtasks'),
          type: 'text',
          values: (task) => (task.subtask_ids.length > 0 ? [String(task.subtask_ids.length)] : []),
          sortValue: (task) => (task.subtask_ids.length > 0 ? String(task.subtask_ids.length).padStart(4, '0') : ''),
        },
        { key: 'updated', label: t('fields.updated'), type: 'date', values: (task) => [shortDate(format, task.updated_at)], sortValue: (task) => task.updated_at },
        { key: 'created', label: tCommon('created'), type: 'date', values: (task) => [shortDate(format, task.created_at)], sortValue: (task) => task.created_at },
        { key: 'owner', label: tCommon('owner'), type: 'select', values: (task) => [tCard(me !== null && task.owner_id === me ? 'ownerYou' : 'ownerOther')] },
        {
          key: NO_GROUP,
          label: t('fields.agent'),
          type: 'multi',
          groupable: false,
          values: (task) => {
            const definition = workflowOf(task)?.definition;
            return [...new Set(runsHere(task, board.states.get(task.id)).map((run) => agentLabel(definition, run.agent)))];
          },
        },
      ]),
    [t, tCard, tCommon, signs, format, projectName, stageOf, stages, workflowOf, taskViews, board.states, me],
  );
  const filterChoices = useMemo(
    () => ({
      project: projects.map((p) => ({ value: String(p.id), label: p.name })),
      stage: stages.map((column) => ({ value: column.key, label: column.label })),
      owner: [{ value: OWNER_ME, label: tCard('ownerYou') }],
      agent: [...new Set(index.fallback ? [...index.byId.values()].flatMap((w) => w.definition?.columns.flatMap((c) => c.agents.map((a) => a.label || a.id)) ?? []) : [])]
        .sort((a, b) => a.localeCompare(b))
        .map((label) => ({ value: label, label })),
    }),
    [projects, stages, index, tCard],
  );

  // By stage, the board's own columns: a card moves between them. By something else, or in another
  // order, the board only shows: a move changes a stage, and a place is in the board's own order.
  const groupBy = schema.groupableProperties.find((property) => property.key === view.groupBy)?.key ?? null;
  const sort = view.sort && (BOARD_PROPERTIES as readonly string[]).includes(view.sort.property) ? (view.sort as { property: BoardProperty; direction: 'asc' | 'desc' }) : null;
  const byStage = groupBy === 'stage';
  const columns = useMemo<BoardColumn[]>(() => {
    if (byStage) return sort ? stages.map((column) => ({ ...column, tasks: schema.applySort(column.tasks, sort) })) : stages;
    const records = sort ? schema.applySort(shown, sort) : shown;
    const name = (group: RecordGroup<Task>) => (groupBy === null ? t('allTasks') : groupLabel(group));
    return plainColumns(schema.groupRecords(records, groupBy).filter((group) => group.records.length > 0).map((group) => ({ ...group, label: name(group) })));
  }, [byStage, groupBy, sort, stages, shown, schema, groupLabel, t]);
  const [folded, setFolded] = useState<ReadonlySet<number>>(new Set());
  const [foldedGroups, setFoldedGroups] = useState<ReadonlySet<string>>(new Set());
  const rows = useMemo(() => (query.view === 'list' ? listRows(columns, folded, foldedGroups) : []), [query.view, columns, folded, foldedGroups]);
  const visible = view.visible.join(' ');
  const look = useMemo<CardLook>(() => ({ fields: new Set(visible.split(' ') as BoardProperty[]), stage: !byStage }), [visible, byStage]);

  // Each card's info, kept while its task and what it says stay the same: a card redraws only when
  // what it shows changed.
  const multiProject = query.project === null && projects.length > 1;
  const infoCache = useRef(new Map<number, CardInfo>());
  const infos = useMemo(() => {
    const next = new Map<number, CardInfo>();
    for (const task of shown) {
      const { needs, line } = taskViews.get(task.id) ?? { needs: null, line: { sign: 'wait', text: null, title: null } as TaskLine };
      const family = task.subtask_ids.length > 0 ? countedSubtasks(task, tasks).map((subtask) => taskViews.get(subtask.id)?.line.sign ?? 'wait') : NO_FAMILY;
      const info: CardInfo = {
        task,
        project: multiProject ? projectName(task) : null,
        stage: stageOf(task),
        definition: workflowOf(task)?.definition ?? null,
        state: board.states.get(task.id) ?? null,
        needs,
        line,
        family,
        mine: me !== null && task.owner_id === me,
      };
      const kept = infoCache.current.get(task.id);
      const same =
        kept &&
        (Object.keys(info) as (keyof CardInfo)[]).every((key) => key === 'family' || kept[key] === info[key]) &&
        kept.family.join() === family.join();
      next.set(task.id, same ? kept : info);
    }
    infoCache.current = next;
    return next;
  }, [shown, tasks, taskViews, workflowOf, board.states, multiProject, projectName, stageOf, me]);
  const infoOf = useCallback(
    (task: Task): CardInfo =>
      infos.get(task.id) ?? {
        task,
        project: null,
        stage: task.stage,
        definition: workflowOf(task)?.definition ?? null,
        state: board.states.get(task.id) ?? null,
        needs: null,
        line: { sign: 'wait', text: null, title: null },
        family: NO_FAMILY,
        mine: false,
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

  // The card of the task that opens beside the board shows: the sheet takes room, and a link may name
  // any task. The List brings its own row in sight (`open`).
  const boardRead = !board.loading && workflowsRead;
  useEffect(() => {
    if (query.task === null || phone || !boardRead) return;
    setSelected(query.task);
    const frame = requestAnimationFrame(() =>
      document.querySelector(`[data-task-id="${query.task}"]`)?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' }),
    );
    return () => cancelAnimationFrame(frame);
  }, [boardRead, phone, query.task]);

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
      const lacks = moveLacks(actions, definition, task, stage);
      if (lacks) {
        const label = columnOf(definition, stage)?.label ?? stage;
        toast.error(t('notMoved', { id: task.id }), t(lacks === 'LandTask' ? 'landsTask' : 'approvesStage', { label }));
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
    [api, actionsOf, workflowOf, board.apply, t],
  );
  const refuseDrop = useCallback((reason: string) => toast.error(t('notTaken'), reason), [t]);
  const canMove = useCallback((task: Task) => byStage && may(actionsOf(task), 'MoveTask'), [byStage, actionsOf]);
  // In another order than the board's own, a drop chooses the stage, not a place in it.
  const drop = useCallback(
    (task: Task, stage: string, before: number | null) => {
      if (sort === null) return move(task, stage, before);
      if (stage !== task.stage) move(task, stage, null);
      else toast({ title: t('ownOrder') });
    },
    [sort, move, t],
  );

  // -- dialogs ----------------------------------------------------------------------------

  const creatable = useMemo(() => creatableProjects(projects), [projects]);
  // Null: closed; `column`: the stage it starts in, else the workflow's own.
  const [newTask, setNewTask] = useState<{ column: BoardColumn | null } | null>(null);
  const newTaskIn = useCallback((column: BoardColumn) => setNewTask({ column }), []);
  const newTaskWorkflow = useCallback((p: Project) => workflowOfTask({ workflow_id: null, project_id: p.id }, index, projectById), [index, projectById]);
  // A column offers "New task" when a project the person may add to has that stage: the board's own, when it shows one.
  const takesNewTask = useCallback(
    (column: BoardColumn) => creatable.some((p) => (query.project === null || p.id === query.project) && startStage(p, column, newTaskWorkflow) !== null),
    [creatable, newTaskWorkflow, query.project],
  );
  const [moveFor, setMoveFor] = useState<number | null>(null);
  const [archiveFor, setArchiveFor] = useState<number | null>(null);
  const [archiving, setArchiving] = useState(false);

  // The section's "New task" (`new=1`): the dialog opens, and `new` leaves the URL.
  useEffect(() => {
    if (!query.newTask) return;
    setNewTask({ column: null });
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
      toast.success(t('archivedOne', { id: task.id }));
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
      newTask: creatable.length > 0 ? () => setNewTask({ column: null }) : null,
      move: () => {
        if (!selectedTask) return;
        if (!may(actionsOf(selectedTask), 'MoveTask')) return void toast.error(t('mayNotMove', { id: selectedTask.id }));
        setMoveFor(selectedTask.id);
      },
      rank: (delta) => {
        if (!selectedTask) return;
        const column = columns.find((c) => c.tasks.some((t) => t.id === selectedTask.id));
        if (!column || column.final) return;
        if (sort) return void toast({ title: t('ownOrder') });
        const step = stepInColumn(column.tasks, selectedTask.id, delta);
        if (step) move(selectedTask, selectedTask.stage, step.before);
      },
      search: () => setSearchFocus((n) => n + 1),
      toggleNeeds: () => change({ needs: !query.needs }),
      toggleDone: () => change({ hideDone: !query.hideDone }),
      nextView: () => {
        const next = BOARD_VIEWS[(BOARD_VIEWS.indexOf(query.view) + 1) % BOARD_VIEWS.length];
        navigate({ view: next, archived: next === 'list' && query.archived });
      },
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
        setFolded((kept) => toggled(kept, parent));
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
  const newButton = creatable.length > 0 && (
    <Button size={phone ? 'icon' : 'md'} onClick={() => setNewTask({ column: null })} title={t('newTaskKey')} aria-label={phone ? t('newTask') : undefined} data-testid="work-new-task">
      {phone ? <Plus size={16} aria-hidden="true" /> : t('newTask')}
    </Button>
  );
  const viewProps = {
    infoOf,
    look,
    workflowOf,
    selected,
    canMove,
    onSelect: setSelected,
    onOpen: openTask,
    onMove: drop,
    onRefuse: refuseDrop,
    onLift: setLifted,
    onNewTask: byStage ? newTaskIn : null,
    takesNewTask,
  };
  // Nothing of the board was read yet: its shape. After an error, the last copy stays.
  const first = board.tasks.size === 0 ? board.loading : !workflowsRead;
  const filtered = query.mine || query.needs || query.hideDone || query.more.length > 0 || searchText !== '';
  const clearFilters = () => {
    setSearchText('');
    change({ mine: false, needs: false, hideDone: false, more: [], q: '' });
  };

  return (
    <div className="work-page" data-testid="work-board">
      <Header title={t('title')} subtitle={title} />
      <div className="work-board-main">
        <div className="work-board-view">
          {!phone && (
            <header className="work-board-head">
              <h1 dir="auto">{project?.name ?? t('name')}</h1>
              {project && shared && (
                <Link href={workProjectPath(shared.workspaceId, project.id)} className="work-board-settings touch-target">
                  <Settings size={14} aria-hidden="true" />
                  {t('projectSettings')}
                </Link>
              )}
              {(needCount > 0 || query.needs) && (
                <button
                  type="button"
                  className="work-board-need touch-target"
                  aria-pressed={query.needs}
                  title={t('needsYouKey')}
                  onClick={() => change({ needs: !query.needs })}
                >
                  {t('needYou', { count: needCount })}
                </button>
              )}
              {newButton}
            </header>
          )}
          <ViewBar
            className="work-board-bar"
            api={views}
            // The view's switches (Mine, Needs you…) are no property: the bar never gets them.
            schema={schema as unknown as DatabaseSchema<Task, BoardViewKey>}
            viewTypes={[
              { type: 'columns', label: t('name'), icon: Columns3 },
              { type: 'list', label: tCommon('list'), icon: List },
            ]}
            records={shown}
            search={searchText}
            onSearchChange={setSearchText}
            searchOptions={{ placeholder: t('search'), compact: query.task !== null, focusKey: searchFocus }}
            defaultFilterProperty="project"
            groupedTypes={['columns']}
            defaultGroupBy="stage"
            // A phone's Board has one group for each state.
            ownGroups={phone && query.view === 'columns'}
            serverFilters={{ properties: ['project', 'stage', 'owner', 'agent'], operators: ['is', 'is_not'], choices: filterChoices }}
            filterSwitches={[
              { id: 'needs', label: t('needsYou'), count: needCount, on: query.needs, onToggle: () => change({ needs: !query.needs }) },
              { id: 'done', label: t('hideDone'), on: query.hideDone, onToggle: () => change({ hideDone: !query.hideDone }) },
            ]}
            singleRow
            iconOnly
            tabs={
              phone ? (
                <Menu
                  trigger={
                    <button type="button" className="work-board-view-name touch-target">
                      <bdi>{view.name}</bdi> <ChevronDown size={14} aria-hidden="true" />
                    </button>
                  }
                  items={views.views.map((item) => ({ id: item.id, label: item.name, checked: item.id === view.id, onSelect: () => views.selectView(item.id) }))}
                />
              ) : undefined
            }
            actions={phone ? newButton || undefined : undefined}
          />
          {board.error && (
            <LoadError className="work-board-notice" onRetry={board.reload}>
              {t('notRead')} {board.error}
            </LoadError>
          )}
          {first && !board.error && <BoardSkeleton rows={query.view === 'list' || phone} />}
          {!first && shown.length === 0 && !(board.error && board.tasks.size === 0) && (
            <EmptyState
              className="work-board-empty"
              icon={<Kanban size={28} aria-hidden="true" />}
              title={filtered ? t('noMatch') : query.archived ? t('noArchived') : t('empty')}
              description={!filtered && !query.archived ? t('emptyHint') : undefined}
              action={
                filtered ? (
                  <Button variant="secondary" onClick={clearFilters}>
                    {t('clearFilters')}
                  </Button>
                ) : !query.archived && creatable.length > 0 ? (
                  <Button onClick={() => setNewTask({ column: null })}>{t('newTask')}</Button>
                ) : undefined
              }
            />
          )}
          {!first && shown.length > 0 &&
            (query.view === 'list' ? (
              <ListView
                {...viewProps}
                columns={columns}
                rows={rows}
                focusSeq={focusSeq}
                open={query.task}
                phone={phone}
                onFold={(id) => setFolded((kept) => toggled(kept, id))}
                onFoldGroup={(key) => setFoldedGroups((kept) => toggled(kept, key))}
              />
            ) : phone ? (
              <PhoneBoard tasks={sort ? schema.applySort(shown, sort) : shown} sorted={sort !== null} infoOf={infoOf} look={look} onOpen={openTask} />
            ) : (
              <ColumnsView {...viewProps} columns={columns} />
            ))}
        </div>
        <BoardSidePanel order={panelOrder} tasks={workspaceTasks(tasks, query)} states={board.states} />
      </div>

      {newTask && api && (
        <NewTaskDialog
          api={api}
          projects={creatable}
          project={query.project}
          workflowOf={newTaskWorkflow}
          column={newTask.column}
          onClose={() => setNewTask(null)}
          onCreated={(task) => {
            setNewTask(null);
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
      <ArchiveDialog api={api} task={archiveTask} busy={archiving} onConfirm={() => void archive()} onCancel={() => setArchiveFor(null)} />
    </div>
  );
}
