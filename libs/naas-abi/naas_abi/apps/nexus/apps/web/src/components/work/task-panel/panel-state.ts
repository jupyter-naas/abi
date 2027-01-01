/** What the task panel's parts share: the task as read, its workflow, and how a write reports. */
import type { WorkApi } from '@/lib/work/api';
import type { TaskMap } from '@/lib/work/board-model';
import type { Task, TaskDetail, TaskState, WorkflowDefinition } from '@/lib/work/types';

export interface PanelState {
  api: WorkApi;
  workspaceId: string;
  task: Task;
  detail: TaskDetail;
  /** The task's workflow, when the workspace's workflows are read. */
  definition: WorkflowDefinition | null;
  /**
   * The workflow that says which column lands. Null when it cannot be known: the workflows, or the
   * project whose workflow the task follows, cannot be read.
   */
  landsBy: WorkflowDefinition | null;
  /** The tasks that hold its landing back now (it comes after them); empty when none does. */
  landsAfter: readonly number[];
  /** The caller's actions on the task (its own read's), less the writes an archived task refuses. */
  allowed: readonly string[] | null;
  /** The workspace's tasks (the board's), for subtasks and "comes after"; null until read. */
  tasks: TaskMap | null;
  /** What the board says of them beyond the task itself (held, runs), with `tasks`. */
  states?: ReadonlyMap<number, TaskState> | null;
  /** Ask for the workspace's tasks (read once, on demand). */
  needTasks: () => void;
  /** Read the task again. */
  reload: () => void;
  /** A write was refused: a 403 shows as a notice in the panel, anything else as a toast. */
  report: (error: unknown, title: string) => void;
  /** A write was done: the panel's notice goes, and the task is read again. */
  done: () => void;
  /** Open another task in the panel. */
  onOpen: (taskId: number) => void;
}
