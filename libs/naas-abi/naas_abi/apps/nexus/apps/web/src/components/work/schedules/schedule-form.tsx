'use client';

/**
 * The schedule's form: a new schedule, or the change of one. The template of each run's task
 * (project, workflow, start column, title, description, links, branches, start agent), then its
 * times: a cron expression in a time zone.
 *
 * While the person types the times, the next due times show (`GET .../schedules/preview`, read
 * `PREVIEW_DELAY_MS` after the last key, on the project the form names). A 422 of the preview
 * shows on its field; a 403 shows no due times (a person may hold a role on one project only),
 * the form still works.
 *
 * A save's 422 shows its reason on the field it names (`field`), else under the form. A 409
 * (someone changed the schedule since it was read) reads it again: the next save starts from
 * it and keeps the person's values.
 */
import { useEffect, useId, useMemo, useState } from 'react';
import { CalendarClock } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import type { WorkspaceWork } from '@/components/work/workspace-work';
import { errorMessage, isWorkError } from '@/lib/work/api';
import {
  PREVIEW_COUNT,
  PREVIEW_DELAY_MS,
  changesOf,
  createInput,
  defaultStartLabel,
  draftFieldOf,
  draftOf,
  draftProblems,
  emptyDraft,
  formatDue,
  rebaseDraft,
  startColumns,
  workflowOfDraft,
  type DraftField,
  type ScheduleDraft,
} from '@/lib/work/schedules';
import type { Project, RecipeOption, Schedule } from '@/lib/work/types';

type Problem = { field: DraftField | null; text: string };

/** The words for a refused save. */
export function scheduleWriteError(error: unknown): Problem {
  if (isWorkError(error, 'invalid')) return { field: draftFieldOf(error.field), text: error.message };
  if (isWorkError(error, 'conflict')) {
    return {
      field: null,
      text: translate(msg('work.schedules.form.changed')),
    };
  }
  if (isWorkError(error, 'forbidden')) return { field: null, text: translate(msg('work.schedules.form.forbidden')) };
  if (isWorkError(error, 'not_found')) return { field: null, text: translate(msg('work.schedules.form.gone')) };
  return { field: null, text: errorMessage(error) };
}

/** The form's input of a draft's key. */
function fieldOfKey(key: keyof ScheduleDraft): DraftField | null {
  if (key === 'projectId') return 'project';
  if (key === 'workflowId') return 'workflow';
  if (key === 'provider' || key === 'model' || key === 'effort') return 'choice';
  if (key === 'lands' || key === 'newBranch') return null;
  return key;
}

/** The zones this browser knows, for the zone field's suggestions. */
function knownZones(): string[] {
  try {
    const intl = Intl as unknown as { supportedValuesOf?: (key: string) => string[] };
    return intl.supportedValuesOf?.('timeZone') ?? [];
  } catch {
    return [];
  }
}

type Preview =
  | { state: 'idle' }
  | { state: 'reading' }
  | { state: 'shown'; due: string[] }
  | { state: 'refused'; field: DraftField | null; text: string }
  | { state: 'hidden' };

/** The next due times of the draft's times, read after a short delay. */
function usePreview(shared: WorkspaceWork, draft: ScheduleDraft): Preview {
  const [preview, setPreview] = useState<Preview>({ state: 'idle' });
  const cron = draft.cron.trim();
  const timezone = draft.timezone.trim();
  const projectId = draft.projectId;
  useEffect(() => {
    if (!cron || !timezone) {
      setPreview({ state: 'idle' });
      return;
    }
    const controller = new AbortController();
    setPreview((current) => (current.state === 'shown' ? current : { state: 'reading' }));
    const timer = setTimeout(() => {
      shared.api.previewSchedule(shared.workspaceId, { cron, timezone, count: PREVIEW_COUNT, projectId }, controller.signal).then(
        (found) => {
          if (!controller.signal.aborted) setPreview({ state: 'shown', due: found.due });
        },
        (error: unknown) => {
          if (controller.signal.aborted) return;
          if (isWorkError(error, 'forbidden') || isWorkError(error, 'not_found')) setPreview({ state: 'hidden' });
          else if (isWorkError(error, 'invalid')) {
            setPreview({ state: 'refused', field: draftFieldOf(error.field), text: error.message });
          } else setPreview({ state: 'hidden' });
        },
      );
    }, PREVIEW_DELAY_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [shared, cron, timezone, projectId]);
  return preview;
}

export interface ScheduleFormProps {
  shared: WorkspaceWork;
  /** The schedule to change; none for a new one. */
  schedule?: Schedule | null;
  /** The projects the person may make a schedule in (`CreateSchedule`): a new one's, and a move's targets. */
  projects: readonly Project[];
  /** The project a new schedule starts in. */
  projectId?: number | null;
  onSaved: (schedule: Schedule) => void;
  onClose: () => void;
}

export function ScheduleForm({ shared, schedule = null, projects, projectId = null, onSaved, onClose }: ScheduleFormProps) {
  const t = useTranslations('work.schedules.form');
  const tCommon = useTranslations('common');
  const ids = {
    project: useId(),
    title: useId(),
    description: useId(),
    cron: useId(),
    timezone: useId(),
    zones: useId(),
    workflow: useId(),
    stage: useId(),
    links: useId(),
    target: useId(),
    newFrom: useId(),
    provider: useId(),
    model: useId(),
    effort: useId(),
  };
  const creating = schedule === null;
  const [base, setBase] = useState<Schedule | null>(schedule);
  const [draft, setDraft] = useState<ScheduleDraft>(() =>
    schedule ? draftOf(schedule) : emptyDraft(projectId ?? (projects.length === 1 ? projects[0].id : null)),
  );
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [touched, setTouched] = useState(false);
  const [profiles, setProfiles] = useState<RecipeOption[] | null>(null);
  const preview = usePreview(shared, draft);
  const zones = useMemo(knownZones, []);

  useEffect(() => {
    const controller = new AbortController();
    shared.api.workflowOptions(shared.workspaceId, controller.signal).then(
      (options) => {
        if (!controller.signal.aborted) setProfiles(options.profiles);
      },
      () => {
        if (!controller.signal.aborted) setProfiles([]);
      },
    );
    return () => controller.abort();
  }, [shared]);

  // The project's own (the one it is in) stays a choice in a change, even without `CreateSchedule`.
  const projectChoices = useMemo(() => {
    const all = shared.projects ?? [];
    const own = schedule ? all.find((p) => p.id === schedule.project_id) : undefined;
    const list = own && !projects.some((p) => p.id === own.id) ? [own, ...projects] : [...projects];
    return list;
  }, [shared.projects, projects, schedule]);
  const workflows = shared.workflows ?? [];
  const workflow = workflowOfDraft(draft, shared.projects ?? [], workflows);
  const columns = startColumns(workflow);
  const profile = profiles?.find((p) => p.id === draft.provider) ?? null;

  const set = <K extends keyof ScheduleDraft>(key: K, value: ScheduleDraft[K]) => {
    setDraft((current) => ({ ...current, [key]: value }));
    // A change of the field a refusal names takes its words away.
    if (problem?.field && problem.field === fieldOfKey(key)) setProblem(null);
  };

  const problems = draftProblems(draft);
  const changes = base ? changesOf(base, draft) : null;
  const ready = Object.keys(problems).length === 0 && (creating || changes !== null);

  const submit = async () => {
    setTouched(true);
    if (!ready || saving) return;
    setSaving(true);
    setProblem(null);
    try {
      const saved =
        creating || !base
          ? await shared.api.createSchedule(draft.projectId as number, createInput(draft))
          : await shared.api.updateSchedule(base.id, changes ?? {});
      onSaved(saved);
      onClose();
    } catch (error) {
      setProblem(scheduleWriteError(error));
      if (base && isWorkError(error, 'conflict')) {
        // The next save starts from the stored schedule: the fields the person changed keep the
        // person's values, the others take the stored ones (another person's change stays).
        const read = base;
        shared.api.schedule(read.id).then(
          (stored) => {
            setDraft((current) => rebaseDraft(read, stored, current));
            setBase(stored);
          },
          () => undefined,
        );
      }
      setSaving(false);
    }
  };

  const errorOf = (field: DraftField): string | null => {
    if (problem?.field === field) return problem.text;
    if (preview.state === 'refused' && preview.field === field) return preview.text;
    if (touched && field in problems) return problems[field as keyof typeof problems] ?? null;
    return null;
  };

  return (
    <Dialog
      title={creating ? t('new') : t('change')}
      icon={<CalendarClock size={18} aria-hidden="true" />}
      onClose={onClose}
      onSubmit={() => void submit()}
      dismissible={!saving}
      size="lg"
      data-testid="work-schedule-form"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            {tCommon('cancel')}
          </Button>
          <Button onClick={() => void submit()} disabled={saving || (!creating && changes === null)} data-testid="work-schedule-save">
            {creating ? t('make') : tCommon('save')}
          </Button>
        </>
      }
    >
      <form
        className="work-schedule-form"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <fieldset className="work-schedule-fieldset">
          <legend className="work-schedule-legend">{t('times')}</legend>
          <div className="work-schedule-pair">
            <Field
              label={t('cron')}
              htmlFor={ids.cron}
              error={errorOf('cron')}
              hint={t('cronHint')}
            >
              <Input
                id={ids.cron}
                value={draft.cron}
                onChange={(event) => set('cron', event.target.value)}
                aria-invalid={errorOf('cron') ? true : undefined}
                spellCheck={false}
                className="font-mono"
                data-testid="work-schedule-cron"
              />
            </Field>
            <Field label={t('timezone')} htmlFor={ids.timezone} error={errorOf('timezone')}>
              <Input
                id={ids.timezone}
                value={draft.timezone}
                list={zones.length > 0 ? ids.zones : undefined}
                onChange={(event) => set('timezone', event.target.value)}
                aria-invalid={errorOf('timezone') ? true : undefined}
                spellCheck={false}
                data-testid="work-schedule-timezone"
              />
              {zones.length > 0 && (
                <datalist id={ids.zones}>
                  {zones.map((zone) => (
                    <option key={zone} value={zone} />
                  ))}
                </datalist>
              )}
            </Field>
          </div>
          <SchedulePreview preview={preview} timezone={draft.timezone.trim()} />
        </fieldset>

        <fieldset className="work-schedule-fieldset">
          <legend className="work-schedule-legend">{t('makes')}</legend>
          <Field label={t('project')} htmlFor={ids.project} error={errorOf('project')}>
            <Select
              id={ids.project}
              value={draft.projectId === null ? '' : String(draft.projectId)}
              onChange={(event) => {
                const value = Number(event.target.value);
                const chosen = Number.isInteger(value) && value > 0 ? value : null;
                set('projectId', chosen);
                if (base !== null) {
                  // A move follows the project's workflow from its first column, unless the person chooses
                  // others: the form shows that. Back in its own project, the schedule's are shown again.
                  const own = draftOf(base);
                  const back = chosen === base.project_id;
                  set('workflowId', back ? own.workflowId : '');
                  set('stage', back ? own.stage : '');
                } else if (draft.workflowId === '') {
                  // On the project's workflow, another project can have other columns.
                  set('stage', '');
                }
              }}
              data-testid="work-schedule-project"
            >
              {draft.projectId === null && <option value="">{t('chooseProject')}</option>}
              {projectChoices.map((project) => (
                <option key={project.id} value={String(project.id)}>
                  {project.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={tCommon('title')} htmlFor={ids.title} error={errorOf('title')}>
            <Input
              id={ids.title}
              value={draft.title}
              maxLength={1000}
              onChange={(event) => set('title', event.target.value)}
              aria-invalid={errorOf('title') ? true : undefined}
              data-autofocus=""
              data-testid="work-schedule-title"
            />
          </Field>
          <Field label={tCommon('description')} htmlFor={ids.description} error={errorOf('description')}>
            <Textarea
              id={ids.description}
              value={draft.description}
              rows={4}
              onChange={(event) => set('description', event.target.value)}
              data-testid="work-schedule-description"
            />
          </Field>
          <div className="work-schedule-pair">
            <Field label={t('workflow')} htmlFor={ids.workflow} error={errorOf('workflow')}>
              <Select
                id={ids.workflow}
                value={draft.workflowId}
                onChange={(event) => {
                  set('workflowId', event.target.value);
                  set('stage', '');
                }}
                data-testid="work-schedule-workflow"
              >
                <option value="">{t('projectWorkflow')}</option>
                {workflows.map((w) => (
                  <option key={w.id} value={String(w.id)}>
                    {w.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={t('startColumn')} htmlFor={ids.stage} error={errorOf('stage')}>
              <Select
                id={ids.stage}
                value={draft.stage}
                onChange={(event) => set('stage', event.target.value)}
                data-testid="work-schedule-stage"
              >
                <option value="">{defaultStartLabel(workflow)}</option>
                {draft.stage && !columns.some((c) => c.id === draft.stage) && (
                  <option value={draft.stage}>{draft.stage}</option>
                )}
                {columns.map((column) => (
                  <option key={column.id} value={column.id}>
                    {column.label}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <Field label={t('links')} htmlFor={ids.links} error={errorOf('links')} hint={t('linksHint')}>
            <Textarea
              id={ids.links}
              value={draft.links}
              rows={2}
              onChange={(event) => set('links', event.target.value)}
              data-testid="work-schedule-links"
            />
          </Field>
        </fieldset>

        <fieldset className="work-schedule-fieldset">
          <legend className="work-schedule-legend">{t('branches')}</legend>
          <Field
            label={t('target')}
            htmlFor={ids.target}
            error={errorOf('target')}
            hint={t('defaultBranch')}
          >
            <Input
              id={ids.target}
              value={draft.target}
              onChange={(event) => set('target', event.target.value)}
              spellCheck={false}
              data-testid="work-schedule-target"
            />
          </Field>
          <div className="work-schedule-checks">
            <Checkbox
              checked={draft.lands}
              onCheckedChange={(checked) => set('lands', checked)}
              label={t('lands')}
              data-testid="work-schedule-lands"
            />
            <Checkbox
              checked={draft.newBranch}
              onCheckedChange={(checked) => set('newBranch', checked)}
              label={t('newBranch')}
              data-testid="work-schedule-new-branch"
            />
          </div>
          {draft.newBranch && (
            <Field
              label={t('newBranchFrom')}
              htmlFor={ids.newFrom}
              error={errorOf('newFrom')}
              hint={t('defaultBranch')}
            >
              <Input
                id={ids.newFrom}
                value={draft.newFrom}
                onChange={(event) => set('newFrom', event.target.value)}
                spellCheck={false}
                data-testid="work-schedule-new-from"
              />
            </Field>
          )}
        </fieldset>

        <fieldset className="work-schedule-fieldset">
          <legend className="work-schedule-legend">{t('startAgent')}</legend>
          <div className="work-schedule-triple">
            <Field label={t('profile')} htmlFor={ids.provider} error={errorOf('choice')}>
              <Select
                id={ids.provider}
                value={draft.provider}
                onChange={(event) => {
                  set('provider', event.target.value);
                  set('model', '');
                  set('effort', '');
                }}
                data-testid="work-schedule-provider"
              >
                <option value="">{t('workflowAgent')}</option>
                {draft.provider && !profiles?.some((p) => p.id === draft.provider) && (
                  <option value={draft.provider}>{draft.provider}</option>
                )}
                {(profiles ?? []).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={t('model')} htmlFor={ids.model}>
              <Select
                id={ids.model}
                value={draft.model}
                disabled={!draft.provider}
                onChange={(event) => set('model', event.target.value)}
                data-testid="work-schedule-model"
              >
                <option value="">{t('profileModel')}</option>
                {draft.model && !profile?.models.includes(draft.model) && <option value={draft.model}>{draft.model}</option>}
                {(profile?.models ?? []).map((model) => (
                  <option key={model} value={model}>
                    {model}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={t('effort')} htmlFor={ids.effort}>
              <Select
                id={ids.effort}
                value={draft.effort}
                disabled={!draft.provider}
                onChange={(event) => set('effort', event.target.value)}
                data-testid="work-schedule-effort"
              >
                <option value="">{t('profileEffort')}</option>
                {draft.effort && !profile?.efforts.includes(draft.effort) && (
                  <option value={draft.effort}>{draft.effort}</option>
                )}
                {(profile?.efforts ?? []).map((effort) => (
                  <option key={effort} value={effort}>
                    {effort}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
        </fieldset>

        {problem && problem.field === null && (
          <Notice tone="error" className="work-schedule-notice">
            <span data-testid="work-schedule-problem">{problem.text}</span>
          </Notice>
        )}
      </form>
    </Dialog>
  );
}

function SchedulePreview({ preview, timezone }: { preview: Preview; timezone: string }) {
  const t = useTranslations('work.schedules.form');
  if (preview.state === 'idle' || preview.state === 'hidden' || preview.state === 'refused') return null;
  return (
    <div className="work-schedule-preview" aria-live="polite" data-testid="work-schedule-preview">
      <p className="work-schedule-preview-title">{t('nextRuns')}</p>
      {preview.state === 'reading' ? (
        <p className="work-schedule-preview-none">{t('reading')}</p>
      ) : preview.due.length === 0 ? (
        <p className="work-schedule-preview-none">{t('never')}</p>
      ) : (
        <ol className="work-schedule-preview-list">
          {preview.due.map((due) => (
            <li key={due} data-testid="work-schedule-due">
              {formatDue(due, timezone)}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
