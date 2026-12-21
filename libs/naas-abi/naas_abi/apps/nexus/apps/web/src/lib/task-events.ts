/**
 * One-line summaries of task events, shared by the sidebar feed and the task
 * drawer's Activity tab. The feed names the task ("moved “Spec” from Ready to
 * Review"); the drawer, already on the task, leaves it out ("moved it from …").
 *
 * A summary is a message of the catalog (`tasks.events.*`), to show with `useText()`
 * after the actor's name; the names it holds (members, stages, labels) are data.
 */

import { formatter as pageFormatter, type Formatter } from '@/i18n/format';
import { msg, type Message, type MessageValues } from '@/i18n/message';
import { formatDay, githubIssueRef, type TaskActivity, type TaskActivityField } from '@/lib/tasks';

export interface TaskEventNames {
  member: (userId: string) => string;
  /** Iteration name; null is the backlog. */
  iteration: (iterationId: string | null) => string;
  stage: (key: string) => string;
  priority: (key: string) => string;
}

/** The groups the feed settings show event kinds in (`tasks.events.groups.<id>`). */
export type TaskEventGroupId = 'tasks' | 'changes' | 'comments';

/** Event kinds grouped as the settings show them; each kind's name is `tasks.events.kinds.<field>`. */
export const TASK_EVENT_GROUPS: { id: TaskEventGroupId; fields: TaskActivityField[] }[] = [
  { id: 'tasks', fields: ['created', 'archived', 'deleted'] },
  {
    id: 'changes',
    fields: ['title', 'content', 'stage', 'assignees', 'priority', 'due_date', 'labels', 'github_issue', 'iteration'],
  },
  { id: 'comments', fields: ['comment_added', 'comment_replied', 'comment_removed'] },
];

/** The summaries of `tasks.events.summary`. */
type SummaryKey =
  | 'created'
  | 'renamed'
  | 'content'
  | 'stage'
  | 'assigned'
  | 'unassigned'
  | 'reassigned'
  | 'assigneesChanged'
  | 'prioritySet'
  | 'priorityRemoved'
  | 'dueDateSet'
  | 'dueDateCleared'
  | 'labelsAdded'
  | 'labelsRemoved'
  | 'labelsAddedRemoved'
  | 'labelsChanged'
  | 'githubLinked'
  | 'githubUnlinked'
  | 'iteration'
  | 'backlog'
  | 'archived'
  | 'restored'
  | 'deleted'
  | 'commented'
  | 'replied'
  | 'commentRemoved'
  | 'changed';

const asList = (value: unknown): string[] => (Array.isArray(value) ? value.map(String) : []);
const asText = (value: unknown): string => (value === null || value === undefined ? '' : String(value));

/**
 * What happened, after the actor's name: "moved “Spec” from Ready to Review".
 * ``withTask`` names the task (the feed); without it the task is "it".
 * ``format`` joins names and writes dates in the page's language (the page's formatter by default).
 */
export function describeTaskEvent(
  entry: TaskActivity,
  names: TaskEventNames,
  { withTask = false, format = pageFormatter() }: { withTask?: boolean; format?: Formatter } = {},
): Message {
  const join = (items: string[]) => format.list(items, { type: 'conjunction' });
  // Every summary knows whether it names the task, and which.
  const base: MessageValues = {
    mode: withTask ? 'feed' : 'task',
    titled: entry.task_title ? 'yes' : 'no',
    task: entry.task_title || '',
  };
  const event = (key: SummaryKey, values: MessageValues = {}) =>
    msg(`tasks.events.summary.${key}`, { ...base, ...values });
  /** A comment's text, quoted after the summary when there is one. */
  const quote = (value: unknown): MessageValues => ({ quoted: asText(value) ? 'yes' : 'no', comment: asText(value) });

  switch (entry.field) {
    case 'created':
      return event('created');
    case 'title':
      return event('renamed', { from: asText(entry.old_value), to: asText(entry.new_value) });
    case 'content':
      return event('content');
    case 'stage':
      return event('stage', {
        from: names.stage(asText(entry.old_value)),
        to: names.stage(asText(entry.new_value)),
      });
    case 'assignees': {
      const before = asList(entry.old_value);
      const after = asList(entry.new_value);
      const added = after.filter((id) => !before.includes(id)).map(names.member);
      const removed = before.filter((id) => !after.includes(id)).map(names.member);
      if (added.length && removed.length) return event('reassigned', { added: join(added), removed: join(removed) });
      if (added.length) return event('assigned', { added: join(added) });
      if (removed.length) return event('unassigned', { removed: join(removed) });
      return event('assigneesChanged');
    }
    case 'priority':
      return entry.new_value
        ? event('prioritySet', { priority: names.priority(asText(entry.new_value)) })
        : event('priorityRemoved');
    case 'due_date':
      return entry.new_value
        ? event('dueDateSet', { date: formatDay(format, asText(entry.new_value)) })
        : event('dueDateCleared');
    case 'labels': {
      const before = asList(entry.old_value);
      const after = asList(entry.new_value);
      const added = after.filter((l) => !before.includes(l));
      const removed = before.filter((l) => !after.includes(l));
      if (added.length && removed.length) {
        return event('labelsAddedRemoved', {
          addedCount: added.length,
          added: join(added),
          removedCount: removed.length,
          removed: join(removed),
        });
      }
      if (added.length) return event('labelsAdded', { count: added.length, added: join(added) });
      if (removed.length) return event('labelsRemoved', { count: removed.length, removed: join(removed) });
      return event('labelsChanged');
    }
    case 'github_issue': {
      const issue = (value: unknown) => githubIssueRef(asText(value)) ?? asText(value);
      return entry.new_value
        ? event('githubLinked', { issue: issue(entry.new_value) })
        : event('githubUnlinked', { issue: issue(entry.old_value) });
    }
    case 'iteration':
      return entry.new_value
        ? event('iteration', { iteration: names.iteration(asText(entry.new_value)) })
        : event('backlog');
    case 'archived':
      return event(entry.new_value ? 'archived' : 'restored');
    case 'deleted':
      return event('deleted');
    case 'comment_added':
      return event('commented', quote(entry.new_value));
    case 'comment_replied':
      return event('replied', {
        replyTo: entry.old_value ? 'yes' : 'no',
        member: entry.old_value ? names.member(asText(entry.old_value)) : '',
        ...quote(entry.new_value),
      });
    case 'comment_removed': {
      const whose = entry.new_value && entry.new_value === entry.actor_id ? 'own' : entry.new_value ? 'member' : 'other';
      return event('commentRemoved', {
        whose,
        member: entry.new_value ? names.member(asText(entry.new_value)) : '',
      });
    }
    default:
      return event('changed', { field: entry.field });
  }
}
