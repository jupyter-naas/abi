/**
 * Workspace tasks as a Notion-style database (`components/database-view`).
 *
 * Properties read display values (stage labels, member names, formatted
 * dates), so filters, search and grouping work on what the user sees. Stages
 * and priorities carry their configured order: board columns follow the stage
 * order and include empty stages; sorting by priority goes most urgent first.
 */

import {
  createSchema,
  type DatabaseSchema,
  type PropertyDef,
  type ViewConfig,
} from '@/components/database-view/model';
import type { DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { mediumDate, type Formatter } from '@/i18n/format';
import { choiceLabel, formatDay, githubIssueRef, type TasksSettings, type Task } from '@/lib/tasks';

export type TaskPropertyKey =
  | 'title'
  | 'stage'
  | 'assignees'
  | 'priority'
  | 'workspace'
  | 'labels'
  | 'github_issue'
  | 'due_date'
  | 'iteration'
  | 'content'
  | 'created_by'
  | 'created_at'
  | 'updated_by'
  | 'updated_at';

export type TaskViewType = 'board' | 'table' | 'gallery' | 'calendar';
export type TaskViewConfig = ViewConfig<TaskPropertyKey, TaskViewType>;
export type TaskSchema = DatabaseSchema<Task, TaskPropertyKey>;

export interface TaskSchemaContext {
  /** Display name of a user id; unknown ids still render. */
  memberName: (userId: string) => string;
  /** Display name of a workspace id; the task stores the id. */
  workspaceName: (workspaceId: string) => string;
  /** Display name of an iteration id ("Oct 19 – Oct 25"). */
  iterationLabel: (iterationId: string) => string;
  /** Stages and priorities, in their configured order. */
  settings: Pick<TasksSettings, 'stages' | 'priorities'>;
  /** A property's name in the page's language (`tasks.properties.<key>`). */
  label: (key: TaskPropertyKey) => string;
  /** Writes dates in the page's language. */
  format: Formatter;
}

const one = (value: string | null | undefined): string[] => (value ? [value] : []);

/** "Oct 24, 2026", "24 oct. 2026": a calendar day (YYYY-MM-DD) or a UTC timestamp's day. */
export function formatDate(format: Formatter, value: string | null): string {
  if (!value) return '';
  // Dates (YYYY-MM-DD) are calendar days; timestamps are UTC instants.
  return value.length === 10 ? formatDay(format, value) : mediumDate(format, value);
}

export function createTaskSchema(ctx: TaskSchemaContext): TaskSchema {
  const properties: PropertyDef<Task, TaskPropertyKey>[] = [
    { key: 'title', label: ctx.label('title'), type: 'title', values: (t) => one(t.title) },
    {
      key: 'stage',
      label: ctx.label('stage'),
      type: 'select',
      values: (t) => one(choiceLabel(ctx.settings.stages, t.stage)),
      options: ctx.settings.stages.map((s) => s.label),
    },
    {
      key: 'assignees',
      label: ctx.label('assignees'),
      type: 'person',
      values: (t) => t.assignee_ids.map(ctx.memberName),
    },
    {
      key: 'priority',
      label: ctx.label('priority'),
      type: 'select',
      values: (t) => one(choiceLabel(ctx.settings.priorities, t.priority)),
      options: ctx.settings.priorities.map((p) => p.label),
    },
    { key: 'workspace', label: ctx.label('workspace'), type: 'select', values: (t) => one(ctx.workspaceName(t.workspace_id)) },
    { key: 'labels', label: ctx.label('labels'), type: 'multi', values: (t) => t.labels.filter(Boolean) },
    // Shown, filtered and grouped as "owner/repo#42"; the task stores the URL.
    { key: 'github_issue', label: ctx.label('github_issue'), type: 'url', values: (t) => one(githubIssueRef(t.github_issue_url)) },
    {
      key: 'due_date',
      label: ctx.label('due_date'),
      type: 'date',
      values: (t) => one(formatDate(ctx.format, t.due_date)),
      sortValue: (t) => t.due_date ?? '',
    },
    {
      key: 'iteration',
      label: ctx.label('iteration'),
      type: 'select',
      values: (t) => one(t.iteration_id ? ctx.iterationLabel(t.iteration_id) : ''),
    },
    { key: 'content', label: ctx.label('content'), type: 'text', values: (t) => one(t.content.trim()) },
    { key: 'created_by', label: ctx.label('created_by'), type: 'person', values: (t) => one(t.created_by && ctx.memberName(t.created_by)) },
    {
      key: 'created_at',
      label: ctx.label('created_at'),
      type: 'date',
      values: (t) => one(formatDate(ctx.format, t.created_at)),
      sortValue: (t) => t.created_at ?? '',
    },
    { key: 'updated_by', label: ctx.label('updated_by'), type: 'person', values: (t) => one(t.updated_by && ctx.memberName(t.updated_by)) },
    {
      key: 'updated_at',
      label: ctx.label('updated_at'),
      type: 'date',
      values: (t) => one(formatDate(ctx.format, t.updated_at)),
      sortValue: (t) => t.updated_at ?? '',
    },
  ];
  return createSchema(properties);
}

export const TASK_PROPERTY_KEYS: TaskPropertyKey[] = [
  'title', 'stage', 'assignees', 'priority', 'workspace', 'labels', 'github_issue', 'due_date', 'iteration',
  'content', 'created_by', 'created_at', 'updated_by', 'updated_at',
];

/** The layouts, in the order the tabs offer them; each is named `tasks.viewTypes.<type>`. */
export const TASK_VIEW_TYPES: TaskViewType[] = ['board', 'table', 'gallery', 'calendar'];

/**
 * The saved views' default names. The tabs replace the saved-view tabs on Tasks, so no page shows
 * them: the layout ids stand in.
 */
const VIEW_DEFAULT_NAMES: Record<TaskViewType, string> = { board: 'board', table: 'table', gallery: 'gallery', calendar: 'calendar' };

const DEFAULT_VISIBLE: Record<TaskViewType, TaskPropertyKey[]> = {
  board: ['assignees', 'priority', 'labels', 'due_date'],
  table: ['stage', 'assignees', 'priority', 'labels', 'due_date', 'updated_at'],
  gallery: ['stage', 'assignees', 'priority', 'labels', 'due_date'],
  calendar: [],
};

function createTaskView(type: TaskViewType, name: string): Omit<TaskViewConfig, 'id'> {
  return {
    name,
    type,
    visible: [...DEFAULT_VISIBLE[type]],
    filters: [],
    sort: type === 'board' ? { property: 'priority', direction: 'asc' } : null,
    groupBy: type === 'board' ? 'stage' : null,
  };
}

/** One saved view (properties, filters, sort, grouping) per user and workspace; its name (an id) is not shown. */
function taskViews(
  storagePrefix: string,
  initial: Omit<TaskViewConfig, 'id'>,
): DatabaseViewsOptions<TaskPropertyKey, TaskViewType> {
  return {
    storagePrefix,
    viewTypeLabels: VIEW_DEFAULT_NAMES,
    propertyKeys: TASK_PROPERTY_KEYS,
    titleKey: 'title',
    createView: createTaskView,
    defaultViews: () => [{ ...initial, visible: [...initial.visible] }],
  };
}

/** The current, last and next iterations: stage columns, most urgent first. */
export const ITERATION_VIEWS = taskViews('nexus.tasks.iteration-view', createTaskView('board', 'iteration'));

/** Inbox: one group per day the requests came in, newest day and request first. */
export const INBOX_VIEWS = taskViews('nexus.tasks.inbox-view.v2', {
  ...createTaskView('table', 'inbox'),
  visible: ['assignees', 'priority', 'labels', 'created_by', 'created_at'],
  sort: { property: 'created_at', direction: 'desc' },
  groupBy: 'created_at',
});

/** Backlog: one group per priority, Urgent to Low, newest first within each. */
export const BACKLOG_VIEWS = taskViews('nexus.tasks.backlog-view.v2', {
  ...createTaskView('table', 'backlog'),
  visible: ['stage', 'assignees', 'priority', 'labels', 'due_date'],
  sort: { property: 'created_at', direction: 'desc' },
  groupBy: 'priority',
});
