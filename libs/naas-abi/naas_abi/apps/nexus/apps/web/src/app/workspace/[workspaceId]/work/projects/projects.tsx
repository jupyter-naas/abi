'use client';

/**
 * /workspace/<id>/work/projects: the workspace's projects in a table, each with its workflow, its open
 * tasks, those that need the reader, its repository and its last change. The numbers are the board's
 * (`useBoard`, `projectNumbers`), live, and each opens the board on them. A row opens the project's
 * settings (`[projectId]/project.tsx`), for whoever reads it.
 *
 * Who may make a project (`CreateProject` on the list) sees "New project"; who may change one
 * (`UpdateProject` on it) picks its workflow in the row. Each write tells the shared list
 * (`noteProject`), so the sidebar shows it at once. A 409 (someone changed the project first) reads
 * the list again and says so; a 422 shows the server's words at the field it names.
 *
 * What is not known is not zero: while a read is on its way the cells are grey bars, and after one
 * that failed they are a dash, with the reason and "Try again" above. A last good copy stays.
 */
import { useCallback, useId, useMemo, useRef, useState, type MouseEvent, type ReactNode } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { ChevronDown, Folder, MoreHorizontal, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate } from '@/i18n/message';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { EmptyState } from '@/components/ui/empty-state';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { Ltr } from '@/components/ui/ltr';
import { Menu } from '@/components/ui/menu';
import { LoadError, Notice } from '@/components/ui/notice';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { StateSign } from '@/components/ui/state-sign';
import { toast } from '@/components/ui/toast';
import { RepositoryField } from '@/components/work/repository-field';
import { moveRowFocus } from '@/components/work/row-focus';
import { pressesRow } from '@/components/work/row-press';
import { Since } from '@/components/work/since';
import { useBoard } from '@/components/work/use-board';
import { useRead } from '@/components/work/use-read';
import { useWorkspaceWork, type WorkspaceWork } from '@/components/work/workspace-work';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { errorMessage, isWorkError } from '@/lib/work/api';
import { taskActions, workflowIndex, workflowOfTask } from '@/lib/work/board-model';
import { repositoryPath } from '@/lib/work/project-page';
import { NO_TASK, projectNumbers, type ProjectNumbers } from '@/lib/work/project-numbers';
import { may, type Project, type Task, type Workflow } from '@/lib/work/types';
import { workPath, workProjectPath } from '../lib/work-route';
import '../work.css';
import '@/components/work/work-table.css';
import './projects.css';

/** The words for a refused project write. */
export function projectWriteError(error: unknown): { field: string | null; text: string } {
  if (isWorkError(error, 'conflict')) {
    return { field: null, text: translate(msg('work.projects.errors.conflict')) };
  }
  if (isWorkError(error, 'invalid')) return { field: error.field ?? error.element, text: error.message };
  if (isWorkError(error, 'forbidden')) return { field: null, text: translate(msg('work.projects.errors.forbidden')) };
  if (isWorkError(error, 'not_found')) return { field: null, text: translate(msg('work.projects.errors.gone')) };
  return { field: null, text: errorMessage(error) };
}

const ALL_TASKS = { projectId: null, archived: false } as const;
const NO_PROJECTS: Project[] = [];

/** A cell's value: on its way, not known (a read failed), or known. */
type Known<T> = { state: 'loading' } | { state: 'unknown' } | { state: 'known'; value: T };

export default function WorkProjectsRoute() {
  const t = useTranslations('work.projects');
  const tWork = useTranslations('work');
  const shared = useWorkspaceWork();
  const board = useBoard(shared, ALL_TASKS);
  const [creating, setCreating] = useState(false);
  const list = useRef<HTMLDivElement>(null);

  useShortcuts([
    ...(shared?.canCreateProject
      ? [{ keys: ['n'], label: t('new'), group: t('title'), run: () => setCreating(true) }]
      : []),
    { keys: ['j'], label: t('next'), group: t('title'), run: () => moveRowFocus(list.current, 1, document.activeElement) },
    { keys: ['k'], label: t('previous'), group: t('title'), run: () => moveRowFocus(list.current, -1, document.activeElement) },
  ]);

  const projects = shared?.projects ?? null;
  const workflows = shared?.workflows ?? null;
  const { tasks, states, waiting, allowed } = board;
  const index = useMemo(() => workflowIndex(workflows ?? []), [workflows]);
  const projectById = useMemo(() => new Map((projects ?? NO_PROJECTS).map((p) => [p.id, p])), [projects]);
  const workflowOf = useCallback((task: Task) => workflowOfTask(task, index, projectById), [index, projectById]);
  const factsOf = useCallback(
    (task: Task) => ({ state: states.get(task.id) ?? null, allowed: taskActions(task, allowed), waiting }),
    [states, waiting, allowed],
  );
  const numbers = useMemo(() => projectNumbers(tasks.values(), { workflowOf, factsOf }), [tasks, workflowOf, factsOf]);

  if (!shared) return null;
  const { canCreateProject, projectsError, workflowsError } = shared;
  // A number needs the tasks and the stages of their workflows.
  const counted = board.read && workflows !== null;
  const failed = (board.error !== null && !board.read) || (workflowsError !== null && workflows === null);
  const numbersOf = (project: Project): Known<ProjectNumbers> =>
    counted ? { state: 'known', value: numbers.get(project.id) ?? NO_TASK } : { state: failed ? 'unknown' : 'loading' };
  const errors = [...new Set([projectsError, workflowsError, board.error].filter((text) => text !== null))];
  const again = () => {
    shared.reload();
    board.reload();
  };

  return (
    <div className="work-page" data-testid="work-projects">
      <Header title={tWork('board.title')} subtitle={t('title')} />
      <div className="work-table-main">
        <PageHeader
          className="work-page-header"
          title={t('title')}
          description={t('description')}
          actions={
            canCreateProject ? (
              <Button onClick={() => setCreating(true)} data-testid="work-new-project">
                <Plus size={14} aria-hidden="true" />
                {t('new')}
              </Button>
            ) : undefined
          }
        />
        <div className="work-page-body">
          {errors.length > 0 && <LoadError onRetry={again}>{errors.join(' ')}</LoadError>}
          {projects === null && projectsError === null && <ProjectsSkeleton />}
          {projects !== null && projects.length === 0 && (
            <EmptyState
              framed
              icon={<Folder size={28} aria-hidden="true" />}
              title={t('empty')}
              description={canCreateProject ? t('emptyCreate') : t('emptyAsk')}
              action={canCreateProject ? <Button onClick={() => setCreating(true)}>{t('new')}</Button> : undefined}
            />
          )}
          {projects !== null && projects.length > 0 && (
            <div ref={list} role="table" aria-label={t('title')} className="work-table">
              <ProjectsHead />
              <div role="rowgroup" className="work-table-body">
                {projects.map((project) => (
                  <ProjectRow
                    key={project.id}
                    shared={shared}
                    project={project}
                    workflows={workflows}
                    workflowsFailed={workflowsError !== null}
                    numbers={numbersOf(project)}
                  />
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
      {creating && <NewProjectDialog shared={shared} onClose={() => setCreating(false)} />}
    </div>
  );
}

function ProjectsHead() {
  const t = useTranslations('work.projects');
  const tCommon = useTranslations('common');
  return (
    <div role="rowgroup">
      <div role="row" className="work-table-row work-table-head work-projects-row">
        <span role="columnheader" data-column="name">{t('columns.project')}</span>
        <span role="columnheader" data-column="workflow">{t('workflow')}</span>
        <span role="columnheader" data-column="open">{t('columns.open')}</span>
        <span role="columnheader" data-column="needs">{t('columns.needs')}</span>
        <span role="columnheader" data-column="repository">{t('repository')}</span>
        <span role="columnheader" data-column="changed">{t('columns.changed')}</span>
        <span role="columnheader" data-column="menu">
          <span className="sr-only">{tCommon('actions')}</span>
        </span>
      </div>
    </div>
  );
}

function ProjectsSkeleton() {
  const t = useTranslations('work.projects');
  return (
    <SkeletonGroup label={t('loading')} className="work-table">
      {[0, 1, 2].map((row) => (
        <div key={row} className="work-table-row work-projects-row min-h-[52px]">
          <div data-column="name"><Skeleton className="w-32 max-w-full" /></div>
          <div data-column="workflow"><Skeleton className="w-20" /></div>
          <div data-column="open"><Skeleton className="w-5" /></div>
          <div data-column="needs"><Skeleton className="w-8" /></div>
          <div data-column="repository"><Skeleton className="w-28 max-w-full" /></div>
          <div data-column="changed"><Skeleton className="w-10" /></div>
          <div data-column="menu" />
        </div>
      ))}
    </SkeletonGroup>
  );
}

/** The value of a cell, or what stands for it: never a zero that nobody counted. */
function Cell<T>({ of, className, children }: { of: Known<T>; className?: string; children: (value: T) => ReactNode }) {
  const t = useTranslations('work.projects');
  if (of.state === 'known') return <>{children(of.value)}</>;
  if (of.state === 'loading') return <Skeleton className={className ?? 'w-6'} />;
  return (
    <span className="work-table-quiet" title={t('notKnown')}>
      <span aria-hidden="true">—</span>
      <span className="sr-only">{t('notKnown')}</span>
    </span>
  );
}

export function ProjectRow({
  shared,
  project,
  workflows,
  workflowsFailed,
  numbers,
}: {
  shared: WorkspaceWork;
  project: Project;
  workflows: Workflow[] | null;
  workflowsFailed: boolean;
  numbers: Known<ProjectNumbers>;
}) {
  const t = useTranslations('work.projects');
  const tCommon = useTranslations('common');
  const router = useRouter();
  const [saving, setSaving] = useState(false);
  const fallback = workflows?.find((w) => w.default) ?? null;
  const workflow = workflows?.find((w) => w.id === project.workflow_id) ?? fallback;
  const settings = workProjectPath(shared.workspaceId, project.id);
  const board = workPath(shared.workspaceId, { project: project.id });
  const openBoard = workPath(shared.workspaceId, { project: project.id, hideDone: true });
  const named: Known<Workflow> = workflow
    ? { state: 'known', value: workflow }
    : { state: workflows === null && !workflowsFailed ? 'loading' : 'unknown' };
  const noneNeeds = numbers.state === 'known' && numbers.value.needs === 0;

  const pickWorkflow = async (workflowId: number) => {
    if (workflowId === project.workflow_id) return;
    setSaving(true);
    try {
      const updated = await shared.api.updateProject(project.id, { workflow_id: workflowId });
      shared.noteProject(updated);
      toast.success(t('workflowChanged'), t('workflowChangedDetail', { name: updated.name }));
    } catch (err) {
      if (isWorkError(err, 'conflict') || isWorkError(err, 'not_found')) shared.reload();
      toast.error(t('workflowNotChanged'), projectWriteError(err).text);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      role="row"
      className="work-table-row work-projects-row"
      data-press=""
      data-project-id={project.id}
      onClick={(event: MouseEvent<HTMLElement>) => {
        if (pressesRow(event)) router.push(settings);
      }}
    >
      <div role="cell" data-column="name">
        <Link href={settings} className="work-table-name" dir="auto" title={project.name} data-work-row="" data-testid="work-project-settings">
          {project.name}
        </Link>
      </div>
      {/* A narrow row says the workflow and the open tasks in one line. */}
      <div role="cell" className="work-projects-narrow work-table-sub" data-testid="work-project-narrow">
        <Cell of={named} className="inline-block w-20 align-middle">{(current) => <bdi>{current.name}</bdi>}</Cell>
        {' · '}
        <Cell of={numbers} className="inline-block w-20 align-middle">{({ open }) => <bdi>{t('openTasks', { count: open })}</bdi>}</Cell>
      </div>
      <div role="cell" data-column="workflow">
        <Cell of={named} className="w-20">
          {(current) =>
            may(project.allowed, 'UpdateProject') ? (
              <Menu
                testId="work-project-workflow"
                disabled={saving}
                trigger={
                  <button
                    type="button"
                    className="work-projects-workflow touch-target"
                    aria-label={t('workflowOf', { name: project.name, workflow: current.name })}
                  >
                    <bdi>{current.name}</bdi>
                    <ChevronDown size={14} aria-hidden="true" />
                  </button>
                }
                items={(workflows ?? []).map((w) => ({
                  id: String(w.id),
                  label: w.default ? t('default', { name: w.name }) : w.name,
                  checked: w.id === current.id,
                  onSelect: () => void pickWorkflow(w.id),
                }))}
                itemTestIdPrefix="work-project-workflow-"
              />
            ) : (
              <span className="work-projects-workflow" data-testid="work-project-workflow-text">
                <bdi>{current.name}</bdi>
              </span>
            )
          }
        </Cell>
      </div>
      <div role="cell" data-column="open" data-testid="work-project-open">
        <Cell of={numbers}>
          {({ open }) => (
            <Link href={openBoard} className="work-table-link touch-target" aria-label={t('openTasksIn', { count: open, name: project.name })}>
              {open}
            </Link>
          )}
        </Cell>
      </div>
      <div role="cell" data-column="needs" data-none={noneNeeds ? '' : undefined} data-testid="work-project-needs">
        <Cell of={numbers}>
          {(value) =>
            value.needs > 0 ? (
              <Link
                href={workPath(shared.workspaceId, { project: project.id, needs: true })}
                className="work-table-link work-table-sign touch-target text-state-need"
                aria-label={t('needYouIn', { count: value.needs, name: project.name })}
              >
                <StateSign state="need" hidden />
                {value.needs}
              </Link>
            ) : (
              <span className="work-table-quiet">{tCommon('none')}</span>
            )
          }
        </Cell>
      </div>
      <div
        role="cell"
        data-column="repository"
        data-unprotected={project.unprotected ? '' : undefined}
        data-testid="work-project-repository"
      >
        {project.repository ? (
          <Ltr className="work-projects-repository-name">{repositoryPath(project.repository)}</Ltr>
        ) : (
          <span className="work-table-sub">{t('notConnected')}</span>
        )}
        {project.unprotected && (
          <span className="work-table-sign work-projects-unprotected">
            <StateSign state="need" size={13} hidden />
            {t('notProtected')}
          </span>
        )}
      </div>
      <div role="cell" data-column="changed" className="work-table-quiet" data-testid="work-project-changed">
        <Cell of={numbers} className="w-10">{({ changed }) => (changed ? <Since at={changed} /> : t('noTask'))}</Cell>
      </div>
      <div role="cell" data-column="menu" className="work-table-menu">
        <Menu
          align="end"
          testId="work-project-menu"
          trigger={
            <Button size="icon" variant="ghost" aria-label={t('menuOf', { name: project.name })}>
              <MoreHorizontal size={16} aria-hidden="true" />
            </Button>
          }
          items={[
            { id: 'board', label: t('openItsBoard'), onSelect: () => router.push(board) },
            { id: 'settings', label: t('settings'), onSelect: () => router.push(settings) },
          ]}
          itemTestIdPrefix="work-project-menu-"
        />
      </div>
    </div>
  );
}

function NewProjectDialog({ shared, onClose }: { shared: WorkspaceWork; onClose: () => void }) {
  const t = useTranslations('work.projects');
  const tCommon = useTranslations('common');
  const nameId = useId();
  const workflowId = useId();
  const [name, setName] = useState('');
  /** Null: the workspace's default, which a new project gets by itself. */
  const [workflow, setWorkflow] = useState<number | null>(null);
  const [repository, setRepository] = useState('');
  const [turn, setTurn] = useState(0);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<{ field: string | null; text: string } | null>(null);
  const repositories = useRead(shared.workspaceId, turn, (signal) => shared.api.repositories(shared.workspaceId, signal));
  const workflows = shared.workflows ?? [];
  const fallback = workflows.find((w) => w.default) ?? null;
  const trimmed = name.trim();

  const submit = async () => {
    if (!trimmed || saving) return;
    setSaving(true);
    setProblem(null);
    let saved: Project;
    try {
      saved = await shared.api.createProject(shared.workspaceId, { name: trimmed, ...(repository ? { repository } : {}) });
    } catch (err) {
      if (isWorkError(err, 'conflict') || isWorkError(err, 'not_found')) shared.reload();
      setProblem(projectWriteError(err));
      setSaving(false);
      return;
    }
    // The project exists from here: a workflow that is refused is said, and the project stays.
    shared.noteProject(saved);
    let refused: string | null = null;
    if (workflow !== null && workflow !== (saved.workflow_id ?? fallback?.id)) {
      try {
        shared.noteProject(await shared.api.updateProject(saved.id, { workflow_id: workflow }));
      } catch (err) {
        refused = projectWriteError(err).text;
      }
    }
    toast.success(t('made'), saved.name);
    if (refused !== null) toast.error(t('workflowNotChanged'), refused);
    onClose();
  };

  const errorAt = (field: string) => (problem?.field === field ? problem.text : null);
  const nameError = errorAt('name');
  const repositoryError = errorAt('repository');
  return (
    <Dialog
      title={t('new')}
      icon={<Folder size={18} aria-hidden="true" />}
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!saving}
      size="md"
      data-testid="work-project-dialog"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            {tCommon('cancel')}
          </Button>
          <Button onClick={() => void submit()} disabled={!trimmed || saving}>
            {t('make')}
          </Button>
        </>
      }
    >
      <form
        className="work-projects-form"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <Field label={tCommon('name')} htmlFor={nameId} error={nameError}>
          <Input
            id={nameId}
            value={name}
            maxLength={256}
            onChange={(event) => setName(event.target.value)}
            aria-invalid={nameError ? true : undefined}
            data-autofocus=""
          />
        </Field>
        {workflows.length > 0 && (
          <Field label={t('workflow')} htmlFor={workflowId}>
            <Select
              id={workflowId}
              value={String(workflow ?? fallback?.id ?? '')}
              onChange={(event) => setWorkflow(Number(event.target.value))}
              data-testid="work-project-dialog-workflow"
            >
              {fallback === null && workflow === null && <option value="">—</option>}
              {workflows.map((w) => (
                <option key={w.id} value={String(w.id)}>
                  {w.default ? t('default', { name: w.name }) : w.name}
                </option>
              ))}
            </Select>
          </Field>
        )}
        <RepositoryField
          value={repository}
          repositories={repositories}
          none={t('notConnected')}
          hint={repository === '' ? t('connectLater') : undefined}
          error={repositoryError}
          onChange={setRepository}
          onAgain={() => setTurn((n) => n + 1)}
        />
        {problem && !nameError && !repositoryError && <Notice tone="error">{problem.text}</Notice>}
      </form>
    </Dialog>
  );
}
