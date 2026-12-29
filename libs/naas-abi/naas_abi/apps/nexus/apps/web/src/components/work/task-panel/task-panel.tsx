'use client';

/**
 * The task panel: the whole task and its runs, and the actions the caller may do on it. One
 * component in two sizes: `side` (the board's side panel, `?task=<n>`) and `full`
 * (`/work/tasks/<n>`, and the phone's task screen, with back to the board).
 *
 * It reads the task with `GET /tasks/{id}` (the caller's `allowed` on it hides what they may
 * not do; the API still decides each write, and a 403 shows as a notice), and reads it again
 * when the workspace's changes name it. A draft being written stays through those reads.
 *
 * Two tabs: Task (the description, runs, notes, files, links, history) and Changes (the task's
 * diff, its line comments and review rounds, and its pull request and landing: `TaskChanges`).
 * The tab stays when another task opens. A tab, once opened, stays mounted (hidden when the other
 * shows): a note or a line comment half written in it stays through a change of tab. Changes is
 * read only when it first opens.
 *
 * Keys (`over` the board's while it is open): `e` edit the description (on the Task tab, which it
 * opens), `m` Move to…, `[` and `]` the previous and next task of the board's order, Esc back to
 * the board.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { FileQuestion } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import { toast } from '@/components/ui/toast';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { useWorkEvents, useWorkspaceWork } from '@/components/work/workspace-work';
import { authFetch } from '@/stores/auth';
import { createAgentSessionsApi, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import { errorMessage, isWorkError } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import { mergeTask, workflowIndex, workflowOfTask, type TaskMap } from '@/lib/work/board-model';
import { columnOrder, neighbours, readBoardOrder } from '@/lib/work/board-order';
import { panelActions } from '@/lib/work/task-panel';
import { may, type Task } from '@/lib/work/types';
import { NothingToLand } from './nothing-to-land';
import { TaskChanges } from './task-changes';
import { TaskComesAfter } from './task-comes-after';
import { TaskDescription } from './task-description';
import { TaskFiles, type DownloadFetch } from './task-files';
import { TaskHeader } from './task-header';
import { TaskHistory } from './task-history';
import { TaskNotes } from './task-notes';
import { TaskRuns } from './task-runs';
import { TaskSubtasks } from './task-subtasks';
import { useTaskDetail } from './use-task-detail';
import { useTextEdit } from './use-text-edit';
import type { PanelState } from './panel-state';
import './task-panel.css';

export type TaskPanelSize = 'side' | 'full';

/** The panel's tabs: the task itself, and its changes. */
export type TaskPanelTab = 'task' | 'changes';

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
  sessionsApi,
  fetchFile,
  initialTab = 'task',
}: TaskPanelProps) {
  const tr = useTranslations('work.task');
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
  // The tabs opened once: each stays mounted from then on.
  const [opened, setOpened] = useState<ReadonlySet<TaskPanelTab>>(() => new Set([initialTab]));
  const show = useCallback((next: TaskPanelTab) => {
    setTab(next);
    setOpened((was) => (was.has(next) ? was : new Set([...was, next])));
  }, []);

  // The workspace's tasks, for subtasks and "comes after": the board's, else read once on demand.
  const [lookup, setLookup] = useState<TaskMap | null>(null);
  const [wanted, setWanted] = useState(false);
  const [lookupReads, setLookupReads] = useState(0);
  const needTasks = useCallback(() => setWanted(true), []);
  useEffect(() => {
    if (boardTasks || !wanted || !api || !workspaceId) return;
    const controller = new AbortController();
    api.board(workspaceId, {}, controller.signal).then(
      (board) => {
        if (!controller.signal.aborted) setLookup(new Map(board.tasks.map((t) => [t.id, t])));
      },
      () => {
        // The panel's own read says what is wrong; the lookup only adds titles and columns.
      },
    );
    return () => controller.abort();
  }, [api, boardTasks, lookupReads, wanted, workspaceId]);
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
  const tasks = boardTasks ?? lookup;

  useEffect(() => {
    setRefusal(null);
    setWritten(null);
    setMoveOpen(false);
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

  const report = useCallback(
    (err: unknown, title: string) => {
      if (isWorkError(err, 'forbidden')) {
        setRefusal(`${title}: you may not do this. ${errorMessage(err)}`);
        reload();
      } else {
        if (isWorkError(err, 'conflict') || isWorkError(err, 'not_found')) reload();
        toast({ tone: 'error', title, detail: errorMessage(err) });
      }
    },
    [reload],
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
      { keys: ['Escape'], label: size === 'side' ? tr('closePanel') : tr('backToBoard'), group: tr('task'), run: onClose },
    ],
    { over: true },
  );

  if (!shared) return null;
  const frame = (body: ReactNode) => (
    <div className={`work-panel work-panel-${size}`} data-testid="work-task-panel" data-size={size}>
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
    return frame(error ? <Notice tone="error">{error.text}</Notice> : <Loading label={tr('loading')} />);
  }

  const panel: PanelState = {
    api: shared.api,
    workspaceId,
    task,
    detail,
    definition,
    allowed,
    tasks,
    needTasks,
    reload,
    report,
    done,
    onOpen,
  };

  return frame(
    <>
      <TaskHeader
        panel={panel}
        size={size}
        project={project}
        title={title}
        moveOpen={moveOpen}
        onMoveOpen={setMoveOpen}
        onClose={onClose}
        onDeleted={onClose}
      />
      <Tabs
        className="work-panel-tabs"
        label={tr('panel')}
        value={tab}
        onChange={show}
        items={[
          { id: 'task', label: tr('task') },
          { id: 'changes', label: tr('changes') },
        ]}
      />
      <div className="work-panel-body">
        {error && <Notice tone="error">{error.text}</Notice>}
        {refusal && (
          <Notice tone="error" className="work-panel-notice">
            {refusal}
          </Notice>
        )}
        <NothingToLand key={task.id} api={shared.api} task={task} />
        {(opened.has('task') || tab === 'task') && (
          <div className="work-panel-tab" role="tabpanel" aria-label={tr('task')} hidden={tab !== 'task'} data-testid="work-tab-task">
            <TaskDescription panel={panel} edit={description} />
            <TaskRuns panel={panel} sessionsApi={sessions} />
            <TaskNotes panel={panel} />
            <TaskFiles panel={panel} fetchFile={fetchFile} />
            <TaskComesAfter panel={panel} definitionOf={definitionOf} />
            <TaskSubtasks panel={panel} definitionOf={definitionOf} />
            <TaskHistory panel={panel} />
          </div>
        )}
        {(opened.has('changes') || tab === 'changes') && (
          <div className="work-panel-tab" role="tabpanel" aria-label={tr('changes')} hidden={tab !== 'changes'} data-testid="work-tab-changes">
            <TaskChanges key={task.id} panel={panel} />
          </div>
        )}
      </div>
    </>,
  );
}
