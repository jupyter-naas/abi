'use client';

/**
 * /workspace/<id>/work/projects: the workspace's projects, each with its workflow. Who may
 * make a project (`CreateProject` on the list) sees "New project"; who may change one
 * (`UpdateProject` on it) sees "Rename" and picks its workflow. Each write tells the shared
 * list (`noteProject`), so the sidebar shows it at once.
 *
 * A 409 (someone changed the project first) reads the list again and says so; a 422 shows
 * the server's words at the field it names.
 */
import { useId, useRef, useState } from 'react';
import Link from 'next/link';
import { Folder, Pencil, Plus } from 'lucide-react';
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
    return { field: null, text: 'Someone changed this project first. The list is read again: try again.' };
  }
  if (isWorkError(error, 'invalid')) return { field: error.field ?? error.element, text: error.message };
  if (isWorkError(error, 'forbidden')) return { field: null, text: 'You may not change this project.' };
  if (isWorkError(error, 'not_found')) return { field: null, text: 'This project is gone.' };
  return { field: null, text: errorMessage(error) };
}

export default function WorkProjectsRoute() {
  const shared = useWorkspaceWork();
  const [dialog, setDialog] = useState<NameDialog | null>(null);
  const list = useRef<HTMLUListElement>(null);

  useShortcuts([
    ...(shared?.canCreateProject
      ? [{ keys: ['n'], label: 'New project', group: 'Projects', run: () => setDialog({ mode: 'create' }) }]
      : []),
    { keys: ['j'], label: 'Next project', group: 'Projects', run: () => moveRowFocus(list.current, 1, document.activeElement) },
    { keys: ['k'], label: 'Previous project', group: 'Projects', run: () => moveRowFocus(list.current, -1, document.activeElement) },
  ]);

  if (!shared) return null;
  const { projects, workflows, projectsError: error, canCreateProject } = shared;

  return (
    <div className="work-page" data-testid="work-projects">
      <Header title="Work" subtitle="Projects" />
      <PageHeader
        className="work-page-header"
        title="Projects"
        badge={projects ? String(projects.length) : undefined}
        description="A project holds tasks. Its workflow says the columns its new tasks move through."
        actions={
          canCreateProject ? (
            <Button onClick={() => setDialog({ mode: 'create' })} data-testid="work-new-project">
              <Plus size={14} aria-hidden="true" />
              New project
            </Button>
          ) : undefined
        }
      />
      <div className="work-page-body">
        {error && <Notice tone="error">{error}</Notice>}
        {projects === null && !error && <Loading label="Loading projects…" />}
        {projects !== null && projects.length === 0 && (
          <EmptyState
            framed
            icon={<Folder size={28} aria-hidden="true" />}
            title="No project yet"
            description={canCreateProject ? 'Make one to give its tasks a workflow.' : 'An admin of this workspace makes them.'}
            action={
              canCreateProject ? <Button onClick={() => setDialog({ mode: 'create' })}>New project</Button> : undefined
            }
          />
        )}
        {projects !== null && projects.length > 0 && (
          <ul ref={list} className="work-projects-list" aria-label="Projects">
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

function ProjectRow({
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
  const selectId = useId();
  const [saving, setSaving] = useState(false);
  const canUpdate = may(project.allowed, 'UpdateProject');
  const fallback = workflows?.find((w) => w.default) ?? null;
  const current = workflows?.find((w) => w.id === project.workflow_id) ?? null;
  const workflowName = current?.name ?? (fallback ? `${fallback.name} (the default)` : '—');

  const pickWorkflow = async (value: string) => {
    const workflowId = Number(value);
    if (!Number.isInteger(workflowId) || workflowId < 1 || workflowId === project.workflow_id) return;
    setSaving(true);
    try {
      const updated = await shared.api.updateProject(project.id, { workflow_id: workflowId });
      shared.noteProject(updated);
      toast.success('Workflow changed', `The new tasks of ${updated.name} follow it.`);
    } catch (err) {
      if (isWorkError(err, 'conflict') || isWorkError(err, 'not_found')) shared.reload();
      toast.error('The workflow did not change', projectWriteError(err).text);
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
        title={`Open the board of ${project.name}`}
      >
        <Folder size={14} aria-hidden="true" />
        <span className="work-projects-name-text">{project.name}</span>
      </Link>
      <div className="work-projects-workflow">
        {canUpdate && workflows && workflows.length > 0 ? (
          <>
            <label htmlFor={selectId} className="work-projects-workflow-label">
              Workflow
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
                  {workflow.name}
                  {workflow.default ? ' (the default)' : ''}
                </option>
              ))}
            </Select>
          </>
        ) : (
          <span className="work-projects-workflow-text">
            <span className="work-projects-workflow-label">Workflow</span> {workflowName}
          </span>
        )}
      </div>
      {canUpdate && (
        <Button variant="ghost" size="sm" onClick={onRename} data-testid="work-project-rename">
          <Pencil size={14} aria-hidden="true" />
          Rename
        </Button>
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
      toast.success(creating ? 'Project made' : 'Project renamed', saved.name);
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
      title={creating ? 'New project' : 'Rename the project'}
      icon={<Folder size={18} aria-hidden="true" />}
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!saving}
      size="sm"
      data-testid="work-project-dialog"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button onClick={() => void submit()} disabled={!trimmed || unchanged || saving}>
            {creating ? 'Make the project' : 'Rename'}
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
        <Field label="Name" htmlFor={inputId} error={nameError}>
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
