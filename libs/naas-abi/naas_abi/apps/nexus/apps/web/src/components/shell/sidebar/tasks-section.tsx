'use client';

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import { History, LayoutGrid, SquareKanban } from 'lucide-react';
import { parseDate, shortDate, type Formatter } from '@/i18n/format';
import { useText } from '@/i18n/message';
import { cn } from '@/lib/utils';
import { useAuthStore } from '@/stores/auth';
import { useTasksStore } from '@/stores/tasks';
import { useWorkspaceStore } from '@/stores/workspace';
import { describeTaskEvent } from '@/lib/task-events';
import {
  UNASSIGNED,
  tasksPath,
  formatWeekRange,
  matchesFilters,
  NO_LABEL,
  NO_PRIORITY,
  parseScope,
  choiceColor,
  choiceLabel,
  scopeIterations,
  scopeOfTask,
  toIsoDate,
  type TaskActivity,
  type TaskColor,
  type TasksFilterKind,
} from '@/lib/tasks';
import { CollapsibleSection } from './collapsible-section';
import { SearchPicker, type SearchPickerOption } from './search-picker';
import { SidebarNewItem } from './sidebar-new-item';
import { getWorkspacePath } from './utils';

// tasks.css only loads on the tasks route: the sidebar colors its own dots.
const DOT: Record<TaskColor, string> = {
  slate: 'bg-slate-400',
  blue: 'bg-blue-500',
  amber: 'bg-amber-500',
  purple: 'bg-purple-500',
  cyan: 'bg-cyan-500',
  green: 'bg-green-500',
  red: 'bg-red-500',
  orange: 'bg-orange-500',
  yellow: 'bg-yellow-500',
  pink: 'bg-pink-500',
};

/** Other people's changes show up within this delay (and on every change made here). */
const FEED_REFRESH_MS = 60_000;

/** "just now", "5 min. ago", "3 hr. ago", "1 day ago", then the date, in the page's language. */
function timeAgo(format: Formatter, justNow: string, value: string | null, now: number): string {
  const date = parseDate(value);
  if (!date) return '';
  const minutes = Math.floor((now - date.getTime()) / 60_000);
  if (minutes < 1) return justNow;
  if (minutes < 48 * 60) return format.relativeTime(date, { now: new Date(now), style: 'short' });
  return shortDate(format, date);
}

/**
 * Tasks dashboard: the workspace's latest task events (created, changed,
 * deleted, commented), newest first, or every task when the feed is turned off
 * in the tasks settings. The assignee, priority and label filters are shared
 * with the Tasks page.
 */
export function TasksSection({ collapsed, detailOnly }: { collapsed: boolean; detailOnly?: boolean }) {
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const userId = useAuthStore((s) => s.user?.id ?? null);
  const pathname = usePathname();
  const router = useRouter();
  const searchParams = useSearchParams();
  const {
    load,
    settings,
    tasks,
    members,
    iterations,
    filters,
    toggleFilter,
    clearFilter,
    loaded,
    error,
    feed,
    refreshFeed,
  } = useTasksStore();
  const [now, setNow] = useState(() => Date.now());
  const t = useTranslations('shell.sidebar.tasks');
  const format = useFormatter();
  const tScopes = useTranslations('tasks.scopes');
  const text = useText();

  useEffect(() => {
    if (workspaceId) void load(workspaceId);
  }, [workspaceId, load]);

  // Picks up other people's events while the sidebar is open (and ages "5 min ago").
  useEffect(() => {
    if (!workspaceId || !settings.feed_enabled) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      setNow(Date.now());
      void refreshFeed();
    }, FEED_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [workspaceId, settings.feed_enabled, refreshFeed]);

  const onTasks = pathname?.includes('/tasks') ?? false;
  const openTaskId = onTasks ? searchParams?.get('task') : null;
  const scopes = useMemo(() => scopeIterations(iterations, toIsoDate(new Date())), [iterations]);
  const currentView = onTasks ? parseScope(searchParams?.get('view')) : 'current';

  const memberName = useMemo(() => {
    const byId = new Map(members.map((m) => [m.user_id, m.name || m.email || t('formerMember')]));
    return (id: string) => byId.get(id) ?? t('formerMember');
  }, [members, t]);
  const iterationById = useMemo(() => new Map(iterations.map((i) => [i.id, i])), [iterations]);

  const shown = useMemo(
    () =>
      tasks
        .filter((t) => !t.archived && matchesFilters(t, filters))
        .sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? '')),
    [tasks, filters],
  );

  const taskById = useMemo(() => new Map(tasks.map((t) => [t.id, t])), [tasks]);
  const filtering = filters.assignees.length + filters.priorities.length + filters.labels.length > 0;
  /** Events of tasks the filters let through; a deleted task's events only show unfiltered. */
  const events = useMemo(
    () =>
      feed.filter((e) => {
        const task = taskById.get(e.task_id);
        return task ? matchesFilters(task, filters) : !filtering;
      }),
    [feed, taskById, filters, filtering],
  );
  const eventNames = useMemo(
    () => ({
      member: memberName,
      iteration: (id: string | null) => {
        const iteration = id ? iterationById.get(id) : undefined;
        return iteration ? formatWeekRange(format, iteration.start_date, iteration.end_date) : t('anotherIterationInline');
      },
      stage: (key: string) => choiceLabel(settings.stages, key),
      priority: (key: string) => choiceLabel(settings.priorities, key),
    }),
    [memberName, iterationById, settings.stages, settings.priorities, t, format],
  );

  const assigneeOptions = useMemo<SearchPickerOption[]>(
    () => [
      { value: UNASSIGNED, label: t('unassigned') },
      ...[...members]
        .sort((a, b) => (a.name || a.email || '').localeCompare(b.name || b.email || ''))
        .map((m) => {
          const name = m.name || m.email || t('formerMember');
          return {
            value: m.user_id,
            label: m.user_id === userId ? t('memberYou', { name }) : name,
            detail: m.name && m.email ? m.email : undefined,
          };
        }),
    ],
    [members, userId, t],
  );

  const priorityOptions = useMemo<SearchPickerOption[]>(
    () => [
      ...settings.priorities.map((p) => ({ value: p.key, label: p.label })),
      { value: NO_PRIORITY, label: t('noPriority') },
    ],
    [settings.priorities, t],
  );

  // Suggested labels first, then every other label already on a task.
  const labelOptions = useMemo<SearchPickerOption[]>(() => {
    const used = tasks.flatMap((t) => t.labels).filter((l) => !settings.suggested_labels.includes(l));
    return [
      ...[...settings.suggested_labels, ...Array.from(new Set(used)).sort()].map((l) => ({ value: l, label: l })),
      { value: NO_LABEL, label: t('noLabel') },
    ];
  }, [tasks, settings.suggested_labels, t]);

  if (!workspaceId) return null;

  const pickers: { kind: TasksFilterKind; items: SearchPickerOption[] }[] = [
    { kind: 'assignees', items: assigneeOptions },
    { kind: 'priorities', items: priorityOptions },
    { kind: 'labels', items: labelOptions },
  ];
  /** "All …", the one selected value's name, or "3 labels". */
  const pickerLabel = ({ kind, items }: (typeof pickers)[number]) => {
    const selected = filters[kind];
    if (selected.length === 0) return t(`pickers.${kind}.all`);
    if (selected.length > 1) return t(`pickers.${kind}.count`, { count: selected.length });
    const option = items.find((o) => o.value === selected[0]);
    return kind === 'assignees' && !option ? memberName(selected[0]) : (option?.label ?? selected[0]);
  };
  const whereLabel = (iterationId: string | null, scope: ReturnType<typeof scopeOfTask>) => {
    if (scope) return tScopes(scope);
    const iteration = iterationId ? iterationById.get(iterationId) : undefined;
    return iteration ? formatWeekRange(format, iteration.start_date, iteration.end_date) : t('anotherIteration');
  };

  return (
    <CollapsibleSection
      id="tasks"
      icon={<SquareKanban size={18} />}
      label={t('label')}
      description={t('description')}
      href={getWorkspacePath(workspaceId, '/tasks')}
      collapsed={collapsed}
      detailOnly={detailOnly}
    >
      <SidebarNewItem
        label={t('newTask')}
        title={t('newTaskTitle')}
        onClick={() => router.push(tasksPath(workspaceId, { view: currentView, newTask: true }))}
      />
      <Link
        href={tasksPath(workspaceId, { view: currentView })}
        aria-current={onTasks && !openTaskId ? 'page' : undefined}
        className="shell-sidebar-home"
      >
        <LayoutGrid size={14} aria-hidden="true" />
        <span>{t('dashboard')}</span>
      </Link>
      <div className="shell-sidebar-home-gutter pb-2 pt-1">
        {pickers.map((picker) => (
          <SearchPicker
            key={`${picker.kind}:${workspaceId}`}
            items={picker.items}
            value={filters[picker.kind]}
            onToggle={(value) => toggleFilter(picker.kind, value)}
            onClear={() => clearFilter(picker.kind)}
            loading={!loaded}
            error={null}
            label={pickerLabel(picker)}
            allLabel={t(`pickers.${picker.kind}.all`)}
            noun={t(`pickers.${picker.kind}.noun`)}
          />
        ))}
      </div>

      {settings.feed_enabled ? (
        <div className="shell-sidebar-home-gutter space-y-0.5">
          {!loaded ? (
            <p className="px-2 py-1 text-xs text-muted-foreground">{t('loadingActivity')}</p>
          ) : events.length === 0 ? (
            <p className="px-2 py-1 text-xs text-muted-foreground">
              {feed.length ? t('noActivityMatches') : t('noActivity')}
            </p>
          ) : (
            <>
              <p className="flex items-center gap-1 px-2 pb-1 text-caption text-muted-foreground">
                <History size={11} aria-hidden="true" /> {t('latestActivity')}
              </p>
              {events.map((entry) => (
                <FeedItem
                  key={entry.id}
                  entry={entry}
                  actor={entry.actor_id ? memberName(entry.actor_id) : t('someone')}
                  summary={text(describeTaskEvent(entry, eventNames, { withTask: true, format }))}
                  when={timeAgo(format, t('justNow'), entry.created_at, now)}
                  // A deleted task has nothing to open.
                  href={
                    taskById.has(entry.task_id)
                      ? tasksPath(workspaceId, {
                          view: scopeOfTask(taskById.get(entry.task_id)!, scopes) ?? currentView,
                          task: entry.task_id,
                        })
                      : null
                  }
                  active={openTaskId === entry.task_id}
                />
              ))}
            </>
          )}
        </div>
      ) : (
        <div className="shell-sidebar-home-gutter space-y-0.5">
          {!loaded ? (
            <p className="px-2 py-1 text-xs text-muted-foreground">{t('loadingTasks')}</p>
          ) : error && tasks.length === 0 ? (
            <p className="px-2 py-1 text-xs text-destructive">{text(error)}</p>
          ) : shown.length === 0 ? (
            <p className="px-2 py-1 text-xs text-muted-foreground">
              {tasks.some((task) => !task.archived) ? t('noTaskMatches') : t('noTasks')}
            </p>
          ) : (
            <>
              <p className="px-2 pb-1 text-caption text-muted-foreground">
                {t('countNewestFirst', { count: shown.length })}
              </p>
              {shown.map((task) => {
                const scope = scopeOfTask(task, scopes);
                const view = scope ?? currentView;
                const names = task.assignee_ids.map(memberName);
                return (
                  <Link
                    key={task.id}
                    href={tasksPath(workspaceId, { view, task: task.id })}
                    title={`${choiceLabel(settings.stages, task.stage)}${names.length ? ` · ${names.join(', ')}` : ''}`}
                    className={cn(
                      'flex w-full items-start gap-2 px-2 py-1.5 text-sm transition-colors',
                      openTaskId === task.id
                        ? 'bg-muted font-medium text-foreground'
                        : 'text-muted-foreground hover:bg-muted hover:text-foreground',
                    )}
                  >
                    <span className={cn('mt-1.5 h-2 w-2 shrink-0 rounded-full', DOT[choiceColor(settings.stages, task.stage)])} />
                    <span className="min-w-0 flex-1">
                      <span dir="auto" className="block truncate own-direction">{task.title}</span>
                      <span className="block truncate text-xs text-muted-foreground">
                        {whereLabel(task.iteration_id, scope)} · {shortDate(format, task.created_at)}
                        {names.length > 0 && ` · ${names.join(', ')}`}
                      </span>
                    </span>
                  </Link>
                );
              })}
            </>
          )}
        </div>
      )}
    </CollapsibleSection>
  );
}

function FeedItem({
  entry,
  actor,
  summary,
  when,
  href,
  active,
}: {
  entry: TaskActivity;
  actor: string;
  summary: string;
  when: string;
  href: string | null;
  active: boolean;
}) {
  const body = (
    <span className="min-w-0 flex-1">
      <span className="line-clamp-2 break-words">
        <span className="font-medium text-foreground">{actor}</span> {summary}
      </span>
      <span className="block text-micro text-muted-foreground" title={entry.created_at ?? undefined}>
        {when}
      </span>
    </span>
  );
  const className = cn(
    'flex w-full items-start gap-2 px-2 py-1 text-xs leading-snug transition-colors',
    active ? 'bg-muted text-foreground' : 'text-muted-foreground',
  );
  return href ? (
    <Link href={href} className={cn(className, !active && 'hover:bg-muted hover:text-foreground')}>
      {body}
    </Link>
  ) : (
    <div className={className}>{body}</div>
  );
}
