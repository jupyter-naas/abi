'use client';

/**
 * The task panel: the whole task and its agents, and the actions the caller may do on it. One
 * component in two sizes: `side` (the board's side sheet, `?task=<n>`) and `full`
 * (`/work/tasks/<n>`, with the facts of the task in a column beside it when there is room).
 *
 * It reads the task with `GET /tasks/{id}` (the caller's `allowed` on it hides what they may
 * not do; the API still decides each write, and a 403 shows as a notice), and reads it again
 * when the workspace's changes name it. A draft being written stays through those reads.
 *
 * At its top, on each tab: the line of its stages, and what it waits for (an agent's question, a
 * landing that failed, or the reader's next step). Then four tabs: Task (the description, subtasks,
 * agents, landing, links, files), Changes (the diff and the review: `TaskChanges`), Notes and
 * History. The tab stays when another task opens. A tab, once opened, stays mounted (hidden when
 * another shows): a line comment half written in it stays through a change of tab. Changes is read
 * only when it first opens. An agent's session shows in place of the tabs (`RunSession`).
 *
 * Keys (`over` the board's while it is open): `e` edit the description (on the Task tab, which it
 * opens), `m` Move to…, `[` and `]` the previous and next task of the board's order, Esc back to
 * the task from a session, then back to the board.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { FileQuestion } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useReadSessions } from '@/components/agent-session/use-read-sessions';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { Tabs } from '@/components/ui/tabs';
import { toast } from '@/components/ui/toast';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { useWorkEvents, useWorkspaceWork } from '@/components/work/workspace-work';
import { authFetch } from '@/stores/auth';
import { createAgentSessionsApi, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import { errorMessage, isWorkError, MAX_BOARD_TASK_IDS } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import { needsYou, runsHere, taskLine, mergeTask, workflowIndex, workflowOfTask, type TaskMap } from '@/lib/work/board-model';
import { columnOrder, neighbours, readBoardOrder } from '@/lib/work/board-order';
import { failedLanding } from '@/lib/work/landing';
import { canSendBack } from '@/lib/work/task-changes';
import { approvingEdges, isLiveRun, manualAgents, panelActions, runsInOrder } from '@/lib/work/task-panel';
import { may, type Board, type Run, type Task, type TaskState } from '@/lib/work/types';
import { KeptSandboxNotice } from './kept-sandbox';
import { LandingAlert } from './landing-alert';
import { PullRequestCard } from './pull-request-card';
import { TaskChanges } from './task-changes';
import { TaskComesAfter } from './task-comes-after';
import { EditDescription, TaskDescription } from './task-description';
import { TaskDetails } from './task-details';
import { TaskFiles, type DownloadFetch } from './task-files';
import { MoveMenu, TaskBar, TaskTitle } from './task-header';
import { TaskHistory } from './task-history';
import { NoteField, TaskNotes } from './task-notes';
import { agentSessionPath, NextStep, RunRequests } from './task-requests';
import { ownsRun, RunSession, TaskRuns } from './task-runs';
import { TaskSubtasks } from './task-subtasks';
import { useLanding } from './use-changes';
import { useTaskDetail } from './use-task-detail';
import { useTextEdit } from './use-text-edit';
import type { PanelState } from './panel-state';
import './task-panel.css';

export type TaskPanelSize = 'side' | 'full';

export type TaskPanelTab = 'task' | 'changes' | 'notes' | 'history';

/** From this width the facts of the task stand beside it, at full size. */
export const ASIDE_FROM_PX = 980;

const NO_RUNS: readonly Run[] = [];
const NO_TASKS: readonly number[] = [];

/** Changes of tasks within this time share one read of the workspace's tasks (when the panel reads them). */
export const LOOKUP_READ_DELAY_MS = 1000;

export interface TaskPanelProps {
  taskId: number;
  size: TaskPanelSize;
  /** Esc: close the side panel, or go back to the board. Also after the task is deleted. */
  onClose: () => void;
  /** Open another task in the same size (`[`, `]`, a subtask, a task it comes after). */
  onOpen: (taskId: number) => void;
  /** The board's visible order of task ids, when the board is open (the side panel). */
  order?: readonly number[] | null;
  /** The board's tasks, when the board read all of the workspace's (no filter): subtasks and "comes after" read them. Else the panel reads them. */
  tasks?: TaskMap | null;
  /** What the board says of its tasks beyond themselves (held, runs), with `tasks` or without. */
  states?: ReadonlyMap<number, TaskState> | null;
  /** For tests: the agent session API (owner check, a run's session view). */
  sessionsApi?: AgentSessionsApi;
  /** For tests: the fetch of a file's bytes. */
  fetchFile?: DownloadFetch;
  /** The tab it opens on (Task by default). */
  initialTab?: TaskPanelTab;
}

export function TaskPanel({
  taskId,
  size,
  onClose,
  onOpen,
  order,
  tasks: boardTasks,
  states: boardStates,
  sessionsApi,
  fetchFile,
  initialTab = 'task',
}: TaskPanelProps) {
  const tr = useTranslations('work.task');
  const tRuns = useTranslations('work.runs');
  const tNotes = useTranslations('work.notes');
  const tHistory = useTranslations('work.history');
  const tDetails = useTranslations('work.details');
  const shared = useWorkspaceWork();
  const api = shared?.api ?? null;
  const workspaceId = shared?.workspaceId ?? '';
  const defaultSessions = useMemo(() => createAgentSessionsApi(authFetch), []);
  const sessions = sessionsApi ?? defaultSessions;
  const { detail, error, reload } = useTaskDetail(api, taskId);
  const [written, setWritten] = useState<Task | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [moveOpen, setMoveOpen] = useState(false);
  const [tab, setTab] = useState<TaskPanelTab>(initialTab);
  const [openRun, setOpenRun] = useState<string | null>(null);
  const [starting, setStarting] = useState<string | null>(null);
  const [files, setFiles] = useState<number | null>(null);
  // The column of facts beside the task, when the panel is wide enough for one.
  const frameRef = useRef<HTMLDivElement>(null);
  const [wide, setWide] = useState(false);
  const [aside, setAside] = useState<HTMLElement | null>(null);
  useLayoutEffect(() => {
    const element = frameRef.current;
    if (size !== 'full' || !element) return;
    const measure = () => setWide(element.clientWidth >= ASIDE_FROM_PX);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [size]);
  // The tabs opened once: each stays mounted from then on.
  const [opened, setOpened] = useState<ReadonlySet<TaskPanelTab>>(() => new Set([initialTab]));
  const show = useCallback((next: TaskPanelTab) => {
    setTab(next);
    setOpenRun(null);
    setOpened((was) => (was.has(next) ? was : new Set([...was, next])));
  }, []);

  // The workspace's tasks, for subtasks and "comes after": the board's, else read once on demand.
  const [lookup, setLookup] = useState<{ tasks: TaskMap; states: ReadonlyMap<number, TaskState> } | null>(null);
  const [wanted, setWanted] = useState(false);
  const [lookupReads, setLookupReads] = useState(0);
  // An archived task has its subtasks in the archive with it, where no board has them.
  const [fromArchive, setFromArchive] = useState<Board | null>(null);
  const needTasks = useCallback(() => setWanted(true), []);
  const archived = detail?.task.id === taskId && detail.task.archived_at !== null;
  useEffect(() => {
    if (boardTasks || !wanted || !api || !workspaceId) return;
    const controller = new AbortController();
    api.board(workspaceId, {}, controller.signal).then(
      (board) => {
        if (controller.signal.aborted) return;
        setLookup({
          tasks: new Map(board.tasks.map((t) => [t.id, t])),
          states: new Map((board.states ?? []).map((state) => [state.task_id, state])),
        });
      },
      () => {
        // The panel's own read says what is wrong; the lookup only adds titles and columns.
      },
    );
    return () => controller.abort();
  }, [api, boardTasks, lookupReads, wanted, workspaceId]);
  const archivedSubtasks = archived ? detail.task.subtask_ids.join(',') : '';
  useEffect(() => {
    setFromArchive(null);
    if (!archivedSubtasks || !api || !workspaceId) return;
    const controller = new AbortController();
    const ids = archivedSubtasks.split(',').map(Number);
    const parts = Array.from({ length: Math.ceil(ids.length / MAX_BOARD_TASK_IDS) }, (_, at) => ids.slice(at * MAX_BOARD_TASK_IDS, (at + 1) * MAX_BOARD_TASK_IDS));
    // Each read on its own: one that fails does not take the others with it.
    void Promise.allSettled(parts.map((taskIds) => api.board(workspaceId, { archived: true, taskIds }, controller.signal))).then((reads) => {
      if (controller.signal.aborted) return;
      const boards = reads.flatMap((read) => (read.status === 'fulfilled' ? [read.value] : []));
      if (boards.length > 0) setFromArchive({ allowed: {}, tasks: boards.flatMap((board) => board.tasks), states: boards.flatMap((board) => board.states ?? []) });
    });
    return () => controller.abort();
  }, [api, archivedSubtasks, workspaceId]);
  // Read it again on a sync, and soon after a change of a task (a subtask or a linked task moved).
  const lookupTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (lookupTimer.current) clearTimeout(lookupTimer.current);
    },
    [],
  );
  useWorkEvents((event) => {
    if (!wanted || boardTasks) return;
    if (event.type === 'sync') return setLookupReads((n) => n + 1);
    const what = readsOf(event.change);
    if ((what.tasks.size === 0 && what.project === null) || lookupTimer.current) return;
    lookupTimer.current = setTimeout(() => {
      lookupTimer.current = null;
      setLookupReads((n) => n + 1);
    }, LOOKUP_READ_DELAY_MS);
  });
  const workspaceTasks = boardTasks ?? lookup?.tasks ?? null;
  const tasks = useMemo<TaskMap | null>(
    () => (fromArchive ? new Map([...(workspaceTasks ?? []), ...fromArchive.tasks.map((t) => [t.id, t] as const)]) : workspaceTasks),
    [fromArchive, workspaceTasks],
  );
  const workspaceStates = boardStates ?? lookup?.states ?? null;
  const states = useMemo<ReadonlyMap<number, TaskState> | null>(
    () => (fromArchive ? new Map([...(workspaceStates ?? []), ...(fromArchive.states ?? []).map((state) => [state.task_id, state] as const)]) : workspaceStates),
    [fromArchive, workspaceStates],
  );

  useEffect(() => {
    setRefusal(null);
    setWritten(null);
    setMoveOpen(false);
    setOpenRun(null);
    setFiles(null);
  }, [taskId]);

  // The task as read, or as a write gave it back when that is newer (a write's answer has no `allowed`).
  const read = detail?.task.id === taskId ? detail.task : null;
  const task = read && written?.id === taskId ? mergeTask(read, written) : read;

  const projects = shared?.projects;
  const workflows = shared?.workflows;
  const index = useMemo(() => workflowIndex(workflows ?? []), [workflows]);
  const projectById = useMemo(() => new Map((projects ?? []).map((p) => [p.id, p])), [projects]);
  const definitionOf = useCallback((t: Task) => workflowOfTask(t, index, projectById)?.definition ?? null, [index, projectById]);
  const definition = task ? definitionOf(task) : null;
  const project = task ? projectById.get(task.project_id) ?? null : null;
  // The caller's actions (its own read's), less the writes an archived task refuses.
  const allowed = task ? panelActions(read?.allowed, task) : null;

  const landing = useLanding(api, taskId, task?.project_id ?? 0);

  // Who may answer an agent of the task: the owner of its session. An agent session's owner is the
  // caller's IAM principal, not the Nexus user id. The owner (or a platform admin) may read it.
  const runs = detail?.task.id === taskId ? detail.runs : NO_RUNS;
  const sessionsOf = (list: readonly Run[]) => list.flatMap((run) => (run.session_id ? [run.session_id] : []));
  const readSessions = useReadSessions(sessions, sessionsOf(runs), sessionsOf(runs.filter(isLiveRun)));
  const you = detail?.you ?? null;
  const asking = runs.filter((run) => run.status === 'needs_you');
  const mineAsk = asking.filter((run) => ownsRun(run, readSessions, you) === true);

  // What the board says of the task, from the panel's own read of its runs; a hold and the tasks it
  // comes after are the board's to say.
  const known = states?.get(taskId) ?? null;
  const state = useMemo<TaskState | null>(
    () => (task ? { task_id: task.id, held: known?.held ?? null, after: known?.after ?? [], after_hold: known?.after_hold ?? null, runs: newestRuns(runs) } : null),
    [known, runs, task],
  );
  const needs =
    task && definition ? needsYou(task, definition, { state, allowed, waiting: new Set(sessionsOf(mineAsk)) }) : null;
  const line = task ? taskLine(task, definition, state, needs) : null;
  // Which column lands is known once the workflows are read, or can't be.
  const workflowsRead = workflows != null || shared?.workflowsError != null;
  // A task that follows its project's workflow, in a project that cannot be read: no workflow says it.
  const landsBy = task && task.workflow_id === null && !project && shared?.projectsError != null ? null : definition;
  const landsAfter = known?.after_hold === 'lands' ? known.after : NO_TASKS;
  // A failure of before is not what is wrong while the task waits for the tasks it comes after.
  const landingAlert = workflowsRead && landsAfter.length === 0;
  const failed = landingAlert && task && detail ? failedLanding(landing.value, landsBy, task.stage, detail.history) : null;
  const sign = failed ? 'fail' : (line?.sign ?? 'wait');
  // A task with no agent at work may be held: only the board's read says so.
  const idle = task !== null && !runsHere(task, state).some(isLiveRun);
  useEffect(() => {
    if (idle && !boardStates) needTasks();
  }, [boardStates, idle, needTasks]);

  const report = useCallback(
    (err: unknown, title: string) => {
      if (isWorkError(err, 'forbidden')) {
        setRefusal(tr('mayNot', { title, detail: errorMessage(err) }));
        reload();
      } else {
        if (isWorkError(err, 'conflict') || isWorkError(err, 'not_found')) reload();
        toast({ tone: 'error', title, detail: errorMessage(err) });
      }
    },
    [reload, tr],
  );
  const done = useCallback(() => {
    setRefusal(null);
    reload();
  }, [reload]);
  const onSaved = useCallback(
    (saved: Task) => {
      setWritten(saved);
      done();
    },
    [done],
  );

  const title = useTextEdit(api, task, 'title', { onSaved, onError: (err) => report(err, tr('titleNotSaved')) });
  const description = useTextEdit(api, task, 'description', {
    onSaved,
    onError: (err) => report(err, tr('descriptionNotSaved')),
  });

  // `[` and `]`: the board's order; else the one it saved in this tab; else the project's.
  const remembered = useMemo(() => (workspaceId ? readBoardOrder(workspaceId) : null), [workspaceId, taskId]); // eslint-disable-line react-hooks/exhaustive-deps
  const projectOrder = useMemo(() => {
    if (!tasks || !task) return null;
    return columnOrder([...tasks.values()].filter((t) => t.project_id === task.project_id), definitionOf);
  }, [definitionOf, task, tasks]);
  const steps = useMemo(() => {
    for (const list of [order ?? null, remembered, projectOrder]) {
      if (list && list.includes(taskId)) return neighbours(list, taskId);
    }
    return { previous: null, next: null };
  }, [order, projectOrder, remembered, taskId]);
  const fromBoard = Boolean((order && order.includes(taskId)) || (remembered && remembered.includes(taskId)));
  useEffect(() => {
    if (!fromBoard && task) needTasks();
  }, [fromBoard, needTasks, task]);

  const canEdit = may(allowed, 'UpdateTask');
  const canMove = may(allowed, 'MoveTask');
  useShortcuts(
    [
      ...(canEdit
        ? [
            {
              keys: ['e'],
              label: tr('editDescription'),
              group: tr('task'),
              run: () => {
                show('task');
                if (!description.editing) description.start();
              },
            },
          ]
        : []),
      ...(canMove ? [{ keys: ['m'], label: tr('moveTo'), group: tr('task'), run: () => setMoveOpen(true) }] : []),
      { keys: ['['], label: tr('previous'), group: tr('task'), run: () => steps.previous !== null && onOpen(steps.previous) },
      { keys: [']'], label: tr('next'), group: tr('task'), run: () => steps.next !== null && onOpen(steps.next) },
      {
        keys: ['Escape'],
        label: size === 'side' ? tr('closePanel') : tr('backToBoard'),
        group: tr('task'),
        run: () => (openRun !== null ? setOpenRun(null) : onClose()),
      },
    ],
    { over: true },
  );

  if (!shared) return null;
  const frame = (body: ReactNode) => (
    <div ref={frameRef} className={`work-panel work-panel-${size}`} data-testid="work-task-panel" data-size={size}>
      {body}
    </div>
  );
  if (error?.gone) {
    return frame(
      <EmptyState
        className="work-panel-gone"
        icon={<FileQuestion size={28} aria-hidden="true" />}
        title={tr('notHere')}
        description={tr('notHereDetail')}
      />,
    );
  }
  if (!task || !detail) {
    return frame(
      error ? (
        <div className="work-panel-scroll">
          <Notice tone="error">
            {error.text}{' '}
            <Button variant="link" size="sm" onClick={reload}>
              {tr('tryAgain')}
            </Button>
          </Notice>
        </div>
      ) : (
        <TaskSkeleton label={tr('loading')} />
      ),
    );
  }

  const panel: PanelState = {
    api: shared.api,
    workspaceId,
    task,
    detail,
    definition,
    landsBy,
    landsAfter,
    allowed,
    tasks,
    states,
    needTasks,
    reload,
    report,
    done,
    onOpen,
  };

  const start = async (agent: string) => {
    setStarting(agent);
    try {
      const run = await shared.api.startRun(task.id, agent);
      done();
      if (run.session_id) setOpenRun(run.id);
    } catch (err) {
      report(err, tRuns('notStarted'));
    } finally {
      setStarting(null);
    }
  };

  const unarchive = async () => {
    try {
      await shared.api.unarchiveTask(task.id);
      done();
    } catch (err) {
      report(err, tr('notUnarchived'));
    }
  };

  // The next step has its own buttons: the list of agents does not show them a second time.
  const startsAbove = needs?.kind === 'by_hand' || needs?.kind === 'held';
  const startable = may(allowed, 'StartRun') && !startsAbove ? manualAgents(definition, task.stage) : [];
  const facts = (
    <>
      <TaskRuns panel={panel} sessions={readSessions} startable={startable} starting={starting} onStart={(agent) => void start(agent)} onOpenRun={setOpenRun} />
      <PullRequestCard panel={panel} landing={landing} brief />
      <TaskComesAfter panel={panel} definitionOf={definitionOf} />
      <TaskFiles panel={panel} fetchFile={fetchFile} />
    </>
  );
  const shownRun = openRun !== null ? (runs.find((run) => run.id === openRun && run.session_id) ?? null) : null;
  const reviews = canSendBack(allowed, definition, task.stage) || approvingEdges(allowed, definition, task).length > 0;
  // On Changes, the review is the box at the end; without one, the next step, a note and the way on.
  const footer = shownRun === null && !(tab === 'changes' && reviews);
  const mySession = runsInOrder(runs).find((run) => isLiveRun(run) && ownsRun(run, readSessions, you) === true)?.session_id ?? null;
  const move = <MoveMenu panel={panel} open={moveOpen} onOpenChange={setMoveOpen} />;
  const tabPanel = (id: TaskPanelTab, label: string, body: ReactNode) =>
    (opened.has(id) || tab === id) && (
      <div className="work-panel-tab" role="tabpanel" aria-label={label} hidden={tab !== id} data-testid={`work-tab-${id}`}>
        {body}
      </div>
    );

  return frame(
    <>
      <div className="work-panel-main" data-tab={tab}>
        <TaskBar panel={panel} size={size} project={project} steps={steps} move={wide || !footer ? move : null} onClose={onClose} onDeleted={onClose} />
        {shownRun && (
          <RunSession
            key={shownRun.id}
            panel={panel}
            run={shownRun}
            mine={ownsRun(shownRun, readSessions, you) === true}
            sessionsApi={sessions}
            onBack={() => setOpenRun(null)}
          />
        )}
        <div className="work-panel-scroll" hidden={shownRun !== null}>
          <TaskTitle panel={panel} title={title} sign={sign} />
          <div className="work-panel-alerts">
            {error && (
              <Notice tone="error">
                {error.text}{' '}
                <Button variant="link" size="sm" onClick={reload}>
                  {tr('tryAgain')}
                </Button>
              </Notice>
            )}
            {refusal && <Notice tone="error">{refusal}</Notice>}
            {task.archived_at && (
              <Notice tone="info">
                <span className="work-panel-archived">
                  {tr('isArchived')}
                  {may(allowed, 'ArchiveTask') && (
                    <Button size="sm" variant="secondary" onClick={() => void unarchive()} data-testid="work-unarchive">
                      {tr('unarchive')}
                    </Button>
                  )}
                </span>
              </Notice>
            )}
            {landingAlert && <LandingAlert key={`landing-${task.id}`} panel={panel} landing={landing} />}
            <KeptSandboxNotice key={`kept-${task.id}`} panel={panel} landing={landing.value} />
            {asking.map((run) => (
              <RunRequests key={run.id} panel={panel} run={run} owner={ownsRun(run, readSessions, you)} sessionsApi={sessions} />
            ))}
            {!(tab === 'changes' && reviews) && (
              <NextStep panel={panel} needs={needs} held={known?.held ?? null} starting={starting} onStart={(agent) => void start(agent)} onChanges={() => show('changes')} />
            )}
          </div>
          <div className="work-panel-tabs">
            <Tabs
              className="flex-1 border-b-0"
              label={tr('panel')}
              value={tab}
              onChange={show}
              items={[
                { id: 'task', label: tr('task') },
                { id: 'changes', label: tr('changes'), count: files || undefined },
                { id: 'notes', label: tNotes('title'), count: detail.notes.length || undefined },
                { id: 'history', label: tHistory('title') },
              ]}
            />
            {tab === 'task' && <EditDescription panel={panel} edit={description} />}
          </div>
          {tabPanel(
            'task',
            tr('task'),
            <>
              <TaskDescription panel={panel} edit={description} />
              <TaskSubtasks panel={panel} definitionOf={definitionOf} />
              {!wide && facts}
            </>,
          )}
          {tabPanel('changes', tr('changes'), <TaskChanges key={task.id} panel={panel} landing={landing} aside={wide ? aside : null} onCount={setFiles} />)}
          {tabPanel('notes', tNotes('title'), <TaskNotes panel={panel} />)}
          {tabPanel('history', tHistory('title'), <TaskHistory panel={panel} />)}
        </div>
        {(may(allowed, 'AddNote') || may(allowed, 'MoveTask') || mySession) && (
          <div className="work-panel-footer" hidden={!footer}>
            {may(allowed, 'AddNote') && <NoteField key={task.id} panel={panel} onAdded={() => show('notes')} />}
            {!wide && mySession && (
              <Link href={agentSessionPath(workspaceId, mySession)} className="work-panel-session-link" data-testid="work-panel-session">
                {tRuns('openSession')}
              </Link>
            )}
            {!wide && footer && move}
          </div>
        )}
      </div>
      {wide && (
        <aside className="work-panel-aside" aria-label={tDetails('title')}>
          <div className="work-panel-aside-part" hidden={tab === 'changes'}>
            <TaskDetails panel={panel} project={project} workflow={workflowOfTask(task, index, projectById)?.name ?? null} />
            {facts}
          </div>
          {/* The Changes tab puts its own facts here. */}
          <div className="work-panel-aside-part" ref={setAside} hidden={tab !== 'changes'} />
        </aside>
      )}
    </>,
  );
}

/** The newest run of each agent of each column: what the board gives of a task's runs. */
function newestRuns(runs: readonly Run[]): Run[] {
  const seen = new Set<string>();
  return runsInOrder(runs).filter((run) => {
    const key = `${run.column}\n${run.agent}`;
    return !seen.has(key) && seen.add(key);
  });
}

/** The shape of a task while it is read. */
function TaskSkeleton({ label }: { label: string }) {
  return (
    <SkeletonGroup label={label} className="work-panel-scroll">
      <Skeleton className="h-3 w-32" />
      <Skeleton className="mt-6 h-6 w-3/4" />
      <Skeleton className="mt-6 h-1 w-full" />
      <Skeleton className="mt-10 h-4 w-1/2" />
      <Skeleton className="mt-6 w-full" />
      <Skeleton className="mt-3 w-11/12" />
      <Skeleton className="mt-3 w-2/3" />
    </SkeletonGroup>
  );
}
