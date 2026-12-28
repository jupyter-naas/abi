'use client';

/**
 * New task (`n`, the board's button, the section's "New task"): its project, its title and its
 * description (Markdown). The work service puts it where its workflow starts a new task. The
 * call carries a key of its own (`idempotency_key`): sent again after a lost answer, it gives
 * the same task.
 */
import { useId, useMemo, useState } from 'react';
import { SquarePlus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Dialog } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { errorMessage, isWorkError, type WorkApi } from '@/lib/work/api';
import type { Project, Task } from '@/lib/work/types';

/** The projects the caller may make a task in (`CreateTask`), by name. */
export function creatableProjects(projects: readonly Project[] | null | undefined): Project[] {
  return (projects ?? []).filter((project) => project.allowed.includes('CreateTask'));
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
  onCreated,
  onClose,
}: {
  api: WorkApi;
  /** The projects the caller may make a task in. */
  projects: Project[];
  /** The project to start with (the board's filter), when the caller may make a task there. */
  project: number | null;
  onCreated: (task: Task) => void;
  onClose: () => void;
}) {
  const t = useTranslations('work.newTask');
  const tCommon = useTranslations('common');
  const ids = { project: useId(), title: useId(), description: useId() };
  const first = projects.find((p) => p.id === project) ?? projects[0] ?? null;
  const [projectId, setProjectId] = useState<number | null>(first?.id ?? null);
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ text: string; field: string | null } | null>(null);
  // One key for this dialog: a second press after a lost answer makes no second task.
  const key = useMemo(newKey, []);

  const ready = projectId !== null && title.trim().length > 0 && !busy;

  const submit = async () => {
    if (!ready || projectId === null) return;
    setBusy(true);
    setError(null);
    try {
      const task = await api.createTask(projectId, {
        title: title.trim(),
        description,
        idempotency_key: key,
      });
      onCreated(task);
    } catch (err) {
      setError({ text: errorMessage(err), field: isWorkError(err, 'invalid') ? (err.field ?? null) : null });
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={t('title')}
      icon={<SquarePlus size={18} aria-hidden="true" />}
      size="lg"
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!busy}
      data-testid="work-new-task-dialog"
      footer={
        <>
          <span className="work-dialog-hint">{t('create')}</span>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            {tCommon('cancel')}
          </Button>
          <Button onClick={() => void submit()} disabled={!ready} data-testid="work-new-task-create">
            {busy ? <Spinner size={14} /> : null}
            {tCommon('create')}
          </Button>
        </>
      }
    >
      {projects.length === 0 ? (
        <Notice tone="info">{t('mayNot')}</Notice>
      ) : (
        <>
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
          <Field
            label={tCommon('description')}
            htmlFor={ids.description}
            hint={t('markdown')}
            error={error?.field === 'description' ? error.text : undefined}
          >
            <Textarea
              id={ids.description}
              value={description}
              rows={8}
              onChange={(event) => setDescription(event.target.value)}
              placeholder={t('descriptionPlaceholder')}
              disabled={busy}
            />
          </Field>
          {error && error.field !== 'title' && error.field !== 'description' && <Notice tone="error">{error.text}</Notice>}
        </>
      )}
    </Dialog>
  );
}
