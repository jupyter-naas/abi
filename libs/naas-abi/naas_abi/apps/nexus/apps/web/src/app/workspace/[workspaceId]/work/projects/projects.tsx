'use client';

/**
 * /workspace/<id>/work/projects: the workspace's projects, each with its workflow. Who may
 * make a project (`CreateProject` on the list) sees "New project"; who may change one
 * (`UpdateProject` on it) sees "Rename" and picks its workflow. Each write tells the shared
 * list (`noteProject`), so the sidebar shows it at once. A project says when a branch its tasks
 * land on is not protected on the forge, with the server's words.
 *
 * A 409 (someone changed the project first) reads the list again and says so; a 422 shows
 * the server's words at the field it names.
 */
import { useId, useRef, useState } from 'react';
import Link from 'next/link';
import { Folder, Pencil, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate } from '@/i18n/message';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { EmptyState } from '@/components/ui/empty-state';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { useWorkspaceWork, type WorkspaceWork } from '@/components/work/workspace-work';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { moveRowFocus } from '@/components/work/row-focus';
import { errorMessage, isWorkError } from '@/lib/work/api';
import { may, type Project, type Workflow } from '@/lib/work/types';
import { workPath } from '../lib/work-route';
import '../work.css';
import './projects.css';

/** The project's name dialog: a new project, or the new name of one. */
type NameDialog = { mode: 'create' } | { mode: 'rename'; project: Project };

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

export default function WorkProjectsRoute() {
  const t = useTranslations('work.projects');
  const tWork = useTranslations('work');
  const shared = useWorkspaceWork();
  const [dialog, setDialog] = useState<NameDialog | null>(null);
  const list = useRef<HTMLUListElement>(null);

  useShortcuts([
    ...(shared?.canCreateProject
      ? [{ keys: ['n'], label: t('new'), group: t('title'), run: () => setDialog({ mode: 'create' }) }]
      : []),
    { keys: ['j'], label: t('next'), group: t('title'), run: () => moveRowFocus(list.current, 1, document.activeElement) },
    { keys: ['k'], label: t('previous'), group: t('title'), run: () => moveRowFocus(list.current, -1, document.activeElement) },
  ]);

  if (!shared) return null;
  const { projects, workflows, projectsError: error, canCreateProject } = shared;

  return (
    <div className="work-page" data-testid="work-projects">
      <Header title={tWork('board.title')} subtitle={t('title')} />
      <PageHeader
        className="work-page-header"
        title={t('title')}
        badge={projects ? String(projects.length) : undefined}
        description={t('description')}
        actions={
          canCreateProject ? (
            <Button onClick={() => setDialog({ mode: 'create' })} data-testid="work-new-project">
              <Plus size={14} aria-hidden="true" />
              {t('new')}
            </Button>
          ) : undefined
        }
      />
      <div className="work-page-body">
        {error && <Notice tone="error">{error}</Notice>}
        {projects === null && !error && <Loading label={t('loading')} />}
        {projects !== null && projects.length === 0 && (
          <EmptyState
            framed
            icon={<Folder size={28} aria-hidden="true" />}
            title={t('empty')}
            description={canCreateProject ? t('emptyCreate') : t('emptyAsk')}
            action={
              canCreateProject ? <Button onClick={() => setDialog({ mode: 'create' })}>{t('new')}</Button> : undefined
            }
          />
        )}
        {projects !== null && projects.length > 0 && (
          <ul ref={list} className="work-projects-list" aria-label={t('title')}>
            {projects.map((project) => (
              <ProjectRow
                key={project.id}
                shared={shared}
                project={project}
                workflows={workflows}
                onRename={() => setDialog({ mode: 'rename', project })}
              />
            ))}
          </ul>
        )}
      </div>
      {dialog && <ProjectNameDialog shared={shared} dialog={dialog} onClose={() => setDialog(null)} />}
    </div>
  );
}

export function ProjectRow({
  shared,
  project,
  workflows,
  onRename,
}: {
  shared: WorkspaceWork;
  project: Project;
  workflows: Workflow[] | null;
  onRename: () => void;
}) {
  const t = useTranslations('work.projects');
  const tCommon = useTranslations('common');
  const selectId = useId();
  const [saving, setSaving] = useState(false);
  const canUpdate = may(project.allowed, 'UpdateProject');
  const fallback = workflows?.find((w) => w.default) ?? null;
  const current = workflows?.find((w) => w.id === project.workflow_id) ?? null;
  const workflowName = current?.name ?? (fallback ? t('default', { name: fallback.name }) : '—');

  const pickWorkflow = async (value: string) => {
    const workflowId = Number(value);
    if (!Number.isInteger(workflowId) || workflowId < 1 || workflowId === project.workflow_id) return;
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
    <li className="work-projects-row" data-project-id={project.id}>
      <Link
        href={workPath(shared.workspaceId, { project: project.id })}
        className="work-projects-name"
        data-work-row=""
        title={t('openBoard', { name: project.name })}
      >
        <Folder size={14} aria-hidden="true" />
        <span className="work-projects-name-text">{project.name}</span>
      </Link>
      <div className="work-projects-workflow">
        {canUpdate && workflows && workflows.length > 0 ? (
          <>
            <label htmlFor={selectId} className="work-projects-workflow-label">
              {t('workflow')}
            </label>
            <Select
              id={selectId}
              value={project.workflow_id === null ? '' : String(project.workflow_id)}
              disabled={saving}
              onChange={(event) => void pickWorkflow(event.target.value)}
              data-testid="work-project-workflow"
            >
              {project.workflow_id === null && <option value="">{workflowName}</option>}
              {workflows.map((workflow) => (
                <option key={workflow.id} value={String(workflow.id)}>
                  {workflow.default ? t('default', { name: workflow.name }) : workflow.name}
                </option>
              ))}
            </Select>
          </>
        ) : (
          <span className="work-projects-workflow-text">
            <span className="work-projects-workflow-label">{t('workflow')}</span> {workflowName}
          </span>
        )}
      </div>
      {canUpdate && (
        <Button variant="ghost" size="sm" onClick={onRename} data-testid="work-project-rename">
          <Pencil size={14} aria-hidden="true" />
          {tCommon('rename')}
        </Button>
      )}
      {project.unprotected && (
        <Notice tone="warning" className="work-projects-unprotected">
          <p>{project.unprotected}</p>
          <p>{t('unprotectedRetry')}</p>
        </Notice>
      )}
    </li>
  );
}

function ProjectNameDialog({
  shared,
  dialog,
  onClose,
}: {
  shared: WorkspaceWork;
  dialog: NameDialog;
  onClose: () => void;
}) {
  const t = useTranslations('work.projects');
  const tCommon = useTranslations('common');
  const inputId = useId();
  const [name, setName] = useState(dialog.mode === 'rename' ? dialog.project.name : '');
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<{ field: string | null; text: string } | null>(null);
  const creating = dialog.mode === 'create';
  const trimmed = name.trim();
  const unchanged = dialog.mode === 'rename' && trimmed === dialog.project.name;

  const submit = async () => {
    if (!trimmed || unchanged || saving) return;
    setSaving(true);
    setProblem(null);
    try {
      const saved = creating
        ? await shared.api.createProject(shared.workspaceId, { name: trimmed })
        : await shared.api.updateProject(dialog.project.id, { name: trimmed });
      shared.noteProject(saved);
      toast.success(creating ? t('made') : t('renamed'), saved.name);
      onClose();
    } catch (err) {
      if (isWorkError(err, 'conflict') || isWorkError(err, 'not_found')) shared.reload();
      setProblem(projectWriteError(err));
      setSaving(false);
    }
  };

  const nameError = problem && (problem.field === 'name' || problem.field === null) ? problem.text : null;
  return (
    <Dialog
      title={creating ? t('new') : t('renameTitle')}
      icon={<Folder size={18} aria-hidden="true" />}
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!saving}
      size="sm"
      data-testid="work-project-dialog"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            {tCommon('cancel')}
          </Button>
          <Button onClick={() => void submit()} disabled={!trimmed || unchanged || saving}>
            {creating ? t('make') : tCommon('rename')}
          </Button>
        </>
      }
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <Field label={tCommon('name')} htmlFor={inputId} error={nameError}>
          <Input
            id={inputId}
            value={name}
            maxLength={256}
            onChange={(event) => setName(event.target.value)}
            aria-invalid={nameError ? true : undefined}
            data-autofocus=""
          />
        </Field>
        {problem && !nameError && (
          <Notice tone="error" className="work-projects-dialog-notice">
            {problem.text}
          </Notice>
        )}
      </form>
    </Dialog>
  );
}
