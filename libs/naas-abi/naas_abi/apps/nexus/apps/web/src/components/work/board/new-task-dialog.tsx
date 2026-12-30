'use client';

/**
 * New task (`n`, the board's button, a column's, the section's): its title, its project, the stage
 * it starts in, its description (Markdown) and its files. Without a stage of its own, the work
 * service puts it where its workflow starts a new task. The call carries a key of its own
 * (`idempotency_key`): sent again after a lost answer, it gives the same task.
 */
import { useId, useMemo, useRef, useState } from 'react';
import { Paperclip, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Dialog } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { errorMessage, isWorkError, type WorkApi } from '@/lib/work/api';
import type { BoardColumn } from '@/lib/work/board-model';
import { fileRefusal, formatSize } from '@/lib/work/task-panel';
import type { Project, Task, Workflow } from '@/lib/work/types';

/** The projects the caller may make a task in (`CreateTask`), by name. */
export function creatableProjects(projects: readonly Project[] | null | undefined): Project[] {
  return (projects ?? []).filter((project) => project.allowed.includes('CreateTask'));
}

type WorkflowOf = (project: Project) => Workflow | null;

/** The stage that the board's column is in the project's workflow, when a new task may start there: not at its end. */
export function startStage(project: Project | null, column: Pick<BoardColumn, 'ids'> | null, workflowOf?: WorkflowOf): string | null {
  const workflow = project && workflowOf?.(project);
  const id = workflow ? column?.ids.get(workflow.id) : undefined;
  return workflow?.definition?.columns.some((item) => item.id === id && !item.final) ? (id ?? null) : null;
}

function newKey(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

export function NewTaskDialog({
  api,
  projects,
  project,
  column = null,
  workflowOf,
  onCreated,
  onClose,
}: {
  api: WorkApi;
  /** The projects the caller may make a task in. */
  projects: Project[];
  /** The project to start with (the board's filter), when the caller may make a task there and its workflow has `column`. */
  project: number | null;
  /** The board's column the person started from: the stage to start with. The project is one that has it. */
  column?: Pick<BoardColumn, 'ids'> | null;
  /** The workflow a new task of the project follows. */
  workflowOf?: WorkflowOf;
  onCreated: (task: Task) => void;
  onClose: () => void;
}) {
  const t = useTranslations('work.newTask');
  const tCommon = useTranslations('common');
  const ids = { project: useId(), stage: useId(), title: useId(), description: useId() };
  const named = projects.find((p) => p.id === project) ?? null;
  const starts = (item: Project) => startStage(item, column, workflowOf) !== null;
  const first = (column && !(named && starts(named)) ? projects.find(starts) : null) ?? named ?? projects[0] ?? null;
  const [projectId, setProjectId] = useState<number | null>(first?.id ?? null);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  // The stage picked, by workflow: another project's workflow may not have it.
  const [picked, setPicked] = useState<{ workflow: number; stage: string } | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const fileInput = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ text: string; field: string | null } | null>(null);
  // One key for this dialog: a second press after a lost answer makes no second task.
  const key = useMemo(newKey, []);

  const chosen = projects.find((p) => p.id === projectId) ?? null;
  const workflow = (chosen && workflowOf?.(chosen)) ?? null;
  // A task does not start at its end.
  const stages = (workflow?.definition?.columns ?? []).filter((item) => !item.final);
  const stage = workflow && picked?.workflow === workflow.id ? picked.stage : (startStage(chosen, column, workflowOf) ?? '');

  const refusal = fileRefusal(files, 0);
  const ready = refusal === null && projectId !== null && title.trim().length > 0 && !busy;

  const submit = async () => {
    if (!ready || projectId === null) return;
    setBusy(true);
    setError(null);
    try {
      const task = await api.createTask(projectId, {
        title: title.trim(),
        description,
        ...(stage ? { stage } : {}),
        idempotency_key: key,
      });
      // The task exists now: a file that fails does not undo it, and can be added there.
      const failed: string[] = [];
      let reason = '';
      for (const file of files) {
        try {
          await api.addFile(task.id, file.name, file, file.type);
        } catch (err) {
          failed.push(file.name);
          reason = errorMessage(err);
        }
      }
      if (failed.length > 0) toast.error(t('filesNotAdded', { id: task.id, count: failed.length }), `${failed.join(', ')}. ${reason}`);
      onCreated(task);
    } catch (err) {
      setError({ text: errorMessage(err), field: isWorkError(err, 'invalid') ? (err.field ?? null) : null });
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={t('title')}
      size="lg"
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!busy}
      data-testid="work-new-task-dialog"
      footer={
        <>
          <span className="flex min-w-0 items-center">
            <input
              ref={fileInput}
              type="file"
              multiple
              hidden
              data-testid="work-new-task-files"
              onChange={(event) => {
                const added = [...(event.target.files ?? [])];
                event.target.value = '';
                setFiles((kept) => [...kept, ...added]);
              }}
            />
            <Button variant="ghost" size="sm" onClick={() => fileInput.current?.click()} disabled={busy || projects.length === 0}>
              <Paperclip size={14} aria-hidden="true" />
              {t('addFiles')}
            </Button>
          </span>
          <span className="work-dialog-hint phone:hidden">{t('create')}</span>
          <Button onClick={() => void submit()} disabled={!ready} data-testid="work-new-task-create">
            {busy ? <Spinner size={14} /> : null}
            {t('createTask')}
          </Button>
        </>
      }
    >
      {projects.length === 0 ? (
        <Notice tone="info">{t('mayNot')}</Notice>
      ) : (
        <>
          <Field label={tCommon('title')} htmlFor={ids.title} error={error?.field === 'title' ? error.text : undefined}>
            <Input
              id={ids.title}
              value={title}
              maxLength={500}
              onChange={(event) => setTitle(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.metaKey && !event.ctrlKey) {
                  event.preventDefault();
                  void submit();
                }
              }}
              placeholder={t('titlePlaceholder')}
              disabled={busy}
              data-autofocus
            />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label={t('project')} htmlFor={ids.project}>
              <Select
                id={ids.project}
                value={projectId ?? ''}
                onChange={(event) => setProjectId(Number(event.target.value) || null)}
                disabled={busy}
              >
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </Select>
            </Field>
            {stages.length > 0 && workflow && (
              <Field label={t('stage')} htmlFor={ids.stage}>
                <Select
                  id={ids.stage}
                  value={stage}
                  onChange={(event) => setPicked({ workflow: workflow.id, stage: event.target.value })}
                  disabled={busy}
                >
                  <option value="">{t('stageStart')}</option>
                  {stages.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.label}
                    </option>
                  ))}
                </Select>
              </Field>
            )}
          </div>
          <Field
            label={tCommon('description')}
            htmlFor={ids.description}
            hint={t('markdown')}
            error={error?.field === 'description' ? error.text : undefined}
          >
            <Textarea
              id={ids.description}
              value={description}
              rows={6}
              onChange={(event) => setDescription(event.target.value)}
              placeholder={t('descriptionPlaceholder')}
              disabled={busy}
            />
          </Field>
          {files.length > 0 && (
            <ul className="m-0 flex list-none flex-wrap gap-2 p-0" aria-label={tCommon('files')}>
              {files.map((file, index) => (
                <li key={`${index}-${file.name}`} className="flex min-w-0 items-center gap-2 bg-muted px-2 py-1 text-xs">
                  <bdi className="truncate">{file.name}</bdi>
                  <span className="text-muted-foreground">{formatSize(file.size)}</span>
                  <button
                    type="button"
                    className="touch-target text-muted-foreground hover:text-foreground"
                    aria-label={t('removeFile', { name: file.name })}
                    disabled={busy}
                    onClick={() => setFiles((kept) => kept.filter((_, at) => at !== index))}
                  >
                    <X size={12} aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          )}
          {refusal && <Notice tone="error">{refusal}</Notice>}
          {error && error.field !== 'title' && error.field !== 'description' && <Notice tone="error">{error.text}</Notice>}
        </>
      )}
    </Dialog>
  );
}
