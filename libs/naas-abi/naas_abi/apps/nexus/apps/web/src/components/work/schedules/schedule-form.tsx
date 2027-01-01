'use client';

/**
 * The schedule's form, in a sheet beside the list: a new schedule, or the change of one. First when it
 * runs (`schedule-times-fields.tsx`), then the task that it makes: its title, its project, the stage it
 * starts in and its description; and three lines that open, each of which says its value while it is
 * closed: the agent (with the workflow), the branch, the files and links.
 *
 * A save's 422 shows its reason on the field it names (`field`), and opens the line that holds it; else
 * it shows above the buttons. A 409 (someone changed the schedule since it was read) reads it again: the
 * next save starts from it and keeps the person's values. The schedule in the form is also the one of the
 * list beside it: a change there (its switch, a file, another person's) is taken at once, unless it is
 * about a field that the person edited, which the 409 then says.
 *
 * The page asks before unsaved changes are lost (`onDirty`, `onLeave`); Cancel discards them. While a save
 * runs or a file is on its way (`onBusy`) the form stays open: what fails is said in it.
 */
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { Paperclip, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Field } from '@/components/ui/field';
import { Fold } from '@/components/ui/fold';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Ltr } from '@/components/ui/ltr';
import { Notice } from '@/components/ui/notice';
import { SideSheet } from '@/components/ui/side-sheet';
import { toast } from '@/components/ui/toast';
import { useChatLauncherShown } from '@/components/shell/chat-launcher';
import type { WorkspaceWork } from '@/components/work/workspace-work';
import { errorMessage, isWorkError } from '@/lib/work/api';
import {
  PREVIEW_DELAY_MS,
  changesOf,
  createInput,
  defaultStartLabel,
  draftCollides,
  draftFieldOf,
  draftOf,
  draftProblems,
  emptyDraft,
  linesOf,
  rebaseDraft,
  scheduleFileRefusal,
  startColumns,
  workflowOfDraft,
  type DraftField,
  type ScheduleDraft,
} from '@/lib/work/schedules';
import { dateOf } from '@/lib/work/schedule-times';
import { formatSize } from '@/lib/work/task-panel';
import type { Project, RecipeOption, Schedule } from '@/lib/work/types';
import { ScheduleFiles } from './schedule-dialogs';
import { TimesFields, usePreview, useTimesForm } from './schedule-times-fields';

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

type Line = 'agent' | 'branch' | 'files';
/** The line that holds a field; the others are always in sight. */
const LINE_OF: Partial<Record<DraftField, Line>> = {
  workflow: 'agent',
  choice: 'agent',
  target: 'branch',
  newFrom: 'branch',
  links: 'files',
};

export interface ScheduleFormProps {
  shared: WorkspaceWork;
  /** The schedule to change; none for a new one. */
  schedule?: Schedule | null;
  /** The projects the person may make a schedule in (`CreateSchedule`): a new one's, and a move's targets. */
  projects: readonly Project[];
  /** The project a new schedule starts in. */
  projectId?: number | null;
  /** A schedule that a save gave back. */
  onSaved: (schedule: Schedule) => void;
  /** A schedule read again after a file of it was added or removed. */
  onChanged: (schedule: Schedule) => void;
  /** The form has changes that are not saved, or none any more. */
  onDirty: (dirty: boolean) => void;
  /** A save runs or a file is on its way, or nothing is any more: the page keeps the form open until then. */
  onBusy: (busy: boolean) => void;
  /** The person leaves with the close button or Escape: the page asks when there are changes. */
  onLeave: () => void;
  /** The form is done: saved, or canceled. */
  onDone: () => void;
}

export function ScheduleForm({
  shared,
  schedule = null,
  projects,
  projectId = null,
  onSaved,
  onChanged,
  onDirty,
  onBusy,
  onLeave,
  onDone,
}: ScheduleFormProps) {
  const t = useTranslations('work.schedules.form');
  const tPage = useTranslations('work.schedules.page');
  const tFiles = useTranslations('work.schedules.dialogs');
  const tNew = useTranslations('work.newTask');
  const tCommon = useTranslations('common');
  const ids = {
    project: useId(),
    title: useId(),
    description: useId(),
    cron: useId(),
    time: useId(),
    days: useId(),
    date: useId(),
    timezone: useId(),
    zones: useId(),
    workflow: useId(),
    stage: useId(),
    links: useId(),
    target: useId(),
    newFrom: useId(),
    choice: useId(),
    model: useId(),
    effort: useId(),
  };
  const creating = schedule === null;
  /** The page's chat button stands in the corner of the sheet: Save stays beside it. */
  const launcher = useChatLauncherShown();
  const [base, setBase] = useState<Schedule | null>(schedule);
  const [first] = useState<ScheduleDraft>(() =>
    schedule ? draftOf(schedule) : emptyDraft(projectId ?? (projects.length === 1 ? projects[0].id : null)),
  );
  const [draft, setDraft] = useState<ScheduleDraft>(first);
  /** What the form holds now, for a read that ends later: the person types on while it runs. */
  const now = useRef({ base, draft });
  useLayoutEffect(() => {
    now.current = { base, draft };
  });
  const [saving, setSaving] = useState(false);
  /** A file of a stored schedule is on its way. */
  const [filing, setFiling] = useState(false);
  const busy = saving || filing;
  const [problem, setProblem] = useState<Problem | null>(null);
  const [touched, setTouched] = useState(false);
  const [profiles, setProfiles] = useState<RecipeOption[] | null>(null);
  const [lines, setLines] = useState<Record<Line, boolean>>({ agent: false, branch: false, files: false });
  /** New schedule: the files that go to it once it is made. */
  const [files, setFiles] = useState<File[]>([]);
  const fileInput = useRef<HTMLInputElement>(null);
  const sheet = useRef<HTMLElement>(null);
  const alive = useRef(true);
  /** The field to go to after a refusal, once its line is open. */
  const [goTo, setGoTo] = useState<{ field: DraftField } | null>(null);

  const set = <K extends keyof ScheduleDraft>(key: K, value: ScheduleDraft[K]) => {
    setDraft((current) => ({ ...current, [key]: value }));
    // A change of the field a refusal names takes its words away.
    if (problem?.field && problem.field === fieldOfKey(key)) setProblem(null);
  };

  const delay = useRef(0);
  const times = useTimesForm(draft.cron, base?.cron ?? null, (cron) => {
    delay.current = 0;
    set('cron', cron);
  });
  const preview = usePreview(shared, draft, delay);

  // Into the sheet when it opens. A menu that opened it gives the focus back to its own button after it
  // closes: once more, then.
  useEffect(() => {
    alive.current = true;
    sheet.current?.focus({ preventScroll: true });
    const timer = setTimeout(() => {
      if (!sheet.current?.contains(document.activeElement)) sheet.current?.focus({ preventScroll: true });
    }, 50);
    return () => {
      alive.current = false;
      clearTimeout(timer);
    };
  }, []);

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
  }, [shared.api, shared.workspaceId]);

  /**
   * The stored schedule under the person's own changes, those of this moment: what differs from the
   * schedule read, or from the draft that a save `sent` (a field put back during it is a change too).
   */
  const rebase = (stored: Schedule, sent?: ScheduleDraft) => {
    const { base: read, draft: current } = now.current;
    if (!read) return;
    const before = sent ?? draftOf(read);
    if (current.cron === before.cron && stored.cron !== before.cron) times.follow(stored.cron);
    setDraft(rebaseDraft(before, stored, current));
    setBase(stored);
  };
  // The list beside the form changed it: taken at once, unless it is about a field the person edited.
  const newer = schedule !== null && base !== null && schedule.version > base.version && !saving ? schedule : null;
  useEffect(() => {
    if (newer && base && !draftCollides(base, newer, draft)) rebase(newer);
    // Once for each version: what the person types later does not bring it back.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [newer]);

  // The project's own (the one it is in) stays a choice in a change, even without `CreateSchedule`.
  const projectChoices = useMemo(() => {
    const all = shared.projects ?? [];
    const own = schedule ? all.find((p) => p.id === schedule.project_id) : undefined;
    return own && !projects.some((p) => p.id === own.id) ? [own, ...projects] : [...projects];
  }, [shared.projects, projects, schedule]);
  const workflows = shared.workflows ?? [];
  const workflow = workflowOfDraft(draft, shared.projects ?? [], workflows);
  const columns = startColumns(workflow);
  const profile = profiles?.find((p) => p.id === draft.provider) ?? null;

  const problems = draftProblems(draft);
  if (!draft.cron.trim() && times.form.choice !== 'cron') {
    const { form } = times;
    problems.cron = translate(
      form.choice === 'week' && form.days.length === 0
        ? msg('work.schedules.problems.days')
        : form.choice === 'month' && dateOf(form) === null
          ? msg('work.schedules.problems.date')
          : msg('work.schedules.problems.time'),
    );
  }
  const changes = base ? changesOf(base, draft) : null;
  const dirty = creating ? files.length > 0 || (Object.keys(draft) as (keyof ScheduleDraft)[]).some((key) => draft[key] !== first[key]) : changes !== null;
  const refusal = files.length > 0 ? scheduleFileRefusal(files, 0) : null;

  useEffect(() => {
    onDirty(dirty);
  }, [dirty, onDirty]);
  useEffect(() => () => onDirty(false), [onDirty]);
  useEffect(() => {
    onBusy(busy);
  }, [busy, onBusy]);
  useEffect(() => () => onBusy(false), [onBusy]);

  /** Open the line that holds the field, and go to it. */
  const show = (field: DraftField) => {
    const line = LINE_OF[field];
    if (line) setLines((open) => ({ ...open, [line]: true }));
    setGoTo({ field });
  };
  useEffect(() => {
    if (!goTo) return;
    const { field } = goTo;
    const part = field === 'cron' && times.form.choice !== 'cron' ? 'time' : field;
    const week = field === 'cron' && times.form.choice === 'week' && times.form.days.length === 0;
    const date = field === 'cron' && times.form.choice === 'month' && dateOf(times.form) === null;
    const target = week
      ? sheet.current?.querySelector<HTMLElement>('.work-schedule-days button')
      : document.getElementById(ids[date ? 'date' : part]);
    target?.focus();
    // Once for each refusal.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [goTo]);

  const sendFiles = async (saved: Schedule): Promise<void> => {
    const failed: string[] = [];
    let reason = '';
    for (const file of files) {
      try {
        await shared.api.addScheduleFile(saved.id, file.name, file, file.type);
      } catch (error) {
        failed.push(file.name);
        reason = errorMessage(error);
      }
    }
    // The schedule is made: a file that fails does not undo it, and can be added to it later.
    if (failed.length > 0) toast.error(t('filesNotAdded', { title: saved.title, count: failed.length }), `${failed.join(', ')}. ${reason}`);
    await shared.api.schedule(saved.id).then(onChanged, () => undefined);
  };

  const submit = async () => {
    setTouched(true);
    if (busy || refusal) return;
    const missing = (['cron', 'timezone', 'title', 'project'] as const).find((field) => field in problems);
    if (missing) {
      show(missing);
      return;
    }
    if (!creating && changes === null) return;
    setSaving(true);
    setProblem(null);
    try {
      const saved =
        creating || !base
          ? await shared.api.createSchedule(draft.projectId as number, createInput(draft))
          : await shared.api.updateSchedule(base.id, changes ?? {});
      onSaved(saved);
      if (creating && files.length > 0) await sendFiles(saved);
      if (!alive.current) return;
      if (!creating && now.current.draft !== draft) {
        // The person typed on while it was saved: the form stays, with what is not saved yet.
        rebase(saved, draft);
        setSaving(false);
      } else onDone();
    } catch (error) {
      if (!alive.current) return;
      const refused = scheduleWriteError(error);
      setProblem(refused);
      if (refused.field) show(refused.field);
      if (base && isWorkError(error, 'conflict')) {
        // The next save starts from the stored schedule: the fields the person changed keep the
        // person's values, the others take the stored ones (another person's change stays).
        shared.api.schedule(base.id).then(
          (stored) => {
            if (alive.current) rebase(stored);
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

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    // A dialog that the form opened sends its keys here too.
    if (event.defaultPrevented || !event.currentTarget.contains(event.target as Node)) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      onLeave();
    } else if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      void submit();
    }
  };

  const title = creating ? t('new') : t('change');
  const line = (name: Line, label: string, value: ReactNode, children: ReactNode) => (
    <Fold
      summary={t.rich('fold', { name: label, value: () => value })}
      open={lines[name]}
      onOpenChange={(open) => {
        // The line of the files stays open while one is on its way: its failure shows there.
        if (name !== 'files' || !filing) setLines((kept) => ({ ...kept, [name]: open }));
      }}
      data-testid={`work-schedule-line-${name}`}
    >
      <div className="work-schedule-line">{children}</div>
    </Fold>
  );

  return (
    <SideSheet
      ref={sheet}
      label={title}
      testId="work-schedule-form"
      className="work-schedule-sheet"
      onKeyDown={onKeyDown}
      footer={
        <footer className="work-schedule-footer" data-launcher={launcher ? '' : undefined}>
          {problem && problem.field === null && (
            <Notice tone="error">
              <span data-testid="work-schedule-problem">{problem.text}</span>
            </Notice>
          )}
          <div className="work-schedule-buttons">
            <Button variant="ghost" onClick={onDone} disabled={busy} data-testid="work-schedule-cancel">
              {tCommon('cancel')}
            </Button>
            <Button
              onClick={() => void submit()}
              disabled={busy || refusal !== null || (!creating && changes === null)}
              data-testid="work-schedule-save"
            >
              {creating ? t('make') : tCommon('save')}
            </Button>
          </div>
        </footer>
      }
    >
      <header className="work-schedule-head">
        <h2>{title}</h2>
        <Button size="icon" variant="ghost" onClick={onLeave} disabled={busy} aria-label={tPage('close')} data-testid="work-schedule-close">
          <X size={16} aria-hidden="true" />
        </Button>
      </header>
      <form
        className="work-schedule-form"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <TimesFields
          ids={ids}
          times={times}
          draft={draft}
          preview={preview}
          errorOf={errorOf}
          onCronText={(cron) => {
            delay.current = PREVIEW_DELAY_MS;
            set('cron', cron);
          }}
          onTimezone={(timezone) => {
            delay.current = PREVIEW_DELAY_MS;
            set('timezone', timezone);
          }}
        />

        <fieldset className="work-schedule-fieldset work-schedule-part">
          <legend className="work-schedule-legend">{t('makes')}</legend>
          <Field label={tCommon('title')} htmlFor={ids.title} error={errorOf('title')}>
            <Input
              id={ids.title}
              value={draft.title}
              maxLength={1000}
              onChange={(event) => set('title', event.target.value)}
              aria-invalid={errorOf('title') ? true : undefined}
              data-testid="work-schedule-title"
            />
          </Field>
          <div className="work-schedule-pair">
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
                aria-invalid={errorOf('project') ? true : undefined}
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
            <Field label={t('startColumn')} htmlFor={ids.stage} error={errorOf('stage')}>
              <Select
                id={ids.stage}
                value={draft.stage}
                onChange={(event) => set('stage', event.target.value)}
                aria-invalid={errorOf('stage') ? true : undefined}
                data-testid="work-schedule-stage"
              >
                <option value="">{defaultStartLabel(workflow)}</option>
                {draft.stage && !columns.some((c) => c.id === draft.stage) && <option value={draft.stage}>{draft.stage}</option>}
                {columns.map((column) => (
                  <option key={column.id} value={column.id}>
                    {column.label}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <Field label={tCommon('description')} htmlFor={ids.description} error={errorOf('description')}>
            <Textarea
              id={ids.description}
              value={draft.description}
              rows={4}
              onChange={(event) => set('description', event.target.value)}
              data-testid="work-schedule-description"
            />
          </Field>
        </fieldset>

        <div className="work-schedule-lines work-schedule-part">
          {line(
            'agent',
            t('agent'),
            <AgentWords draft={draft} profile={profile} workflow={workflows.find((w) => String(w.id) === draft.workflowId)?.name ?? null} />,
            <>
              <Field label={t('profile')} htmlFor={ids.choice} error={errorOf('choice')}>
                <Select
                  id={ids.choice}
                  value={draft.provider}
                  onChange={(event) => {
                    set('provider', event.target.value);
                    set('model', '');
                    set('effort', '');
                  }}
                  data-testid="work-schedule-provider"
                >
                  <option value="">{t('workflowAgent')}</option>
                  {draft.provider && !profiles?.some((p) => p.id === draft.provider) && <option value={draft.provider}>{draft.provider}</option>}
                  {(profiles ?? []).map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </Select>
              </Field>
              <div className="work-schedule-pair">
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
                    {draft.effort && !profile?.efforts.includes(draft.effort) && <option value={draft.effort}>{draft.effort}</option>}
                    {(profile?.efforts ?? []).map((effort) => (
                      <option key={effort} value={effort}>
                        {effort}
                      </option>
                    ))}
                  </Select>
                </Field>
              </div>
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
            </>,
          )}
          {line(
            'branch',
            t('branch'),
            <BranchWords draft={draft} />,
            <>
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
              {draft.newBranch ? (
                <Field label={t('newBranchFrom')} htmlFor={ids.newFrom} error={errorOf('newFrom')} hint={t('defaultBranch')}>
                  <Input
                    id={ids.newFrom}
                    dir="ltr"
                    value={draft.newFrom}
                    onChange={(event) => set('newFrom', event.target.value)}
                    spellCheck={false}
                    data-testid="work-schedule-new-from"
                  />
                </Field>
              ) : (
                <Field label={t('target')} htmlFor={ids.target} error={errorOf('target')} hint={t('defaultBranch')}>
                  <Input
                    id={ids.target}
                    dir="ltr"
                    value={draft.target}
                    onChange={(event) => set('target', event.target.value)}
                    spellCheck={false}
                    data-testid="work-schedule-target"
                  />
                </Field>
              )}
            </>,
          )}
          {line(
            'files',
            t('filesAndLinks'),
            <FilesWords files={creating ? files.length : (schedule?.files.length ?? 0)} links={linesOf(draft.links).length} />,
            <>
              {creating ? (
                <div>
                  {files.length > 0 && (
                    <ul className="work-schedule-files" aria-label={tCommon('files')}>
                      {files.map((file, index) => (
                        <li key={`${index}-${file.name}`} className="work-schedule-file" data-testid="work-schedule-new-file">
                          <bdi className="work-schedule-file-name">{file.name}</bdi>
                          <span className="work-schedule-meta">{formatSize(file.size)}</span>
                          <Button
                            size="icon"
                            variant="ghost"
                            aria-label={tNew('removeFile', { name: file.name })}
                            onClick={() => setFiles((kept) => kept.filter((_, at) => at !== index))}
                          >
                            <X size={14} aria-hidden="true" />
                          </Button>
                        </li>
                      ))}
                    </ul>
                  )}
                  {refusal && <Notice tone="error">{refusal}</Notice>}
                  <input
                    ref={fileInput}
                    type="file"
                    multiple
                    hidden
                    data-testid="work-schedule-new-files"
                    onChange={(event) => {
                      const added = [...(event.target.files ?? [])];
                      event.target.value = '';
                      setFiles((kept) => [...kept, ...added]);
                    }}
                  />
                  <div className="work-schedule-files-add">
                    <Button size="sm" variant="secondary" disabled={saving} onClick={() => fileInput.current?.click()}>
                      <Paperclip size={12} aria-hidden="true" />
                      {tFiles('add')}
                    </Button>
                    <span className="work-schedule-meta">{t('filesLater')}</span>
                  </div>
                </div>
              ) : (
                schedule && (
                  <div>
                    <p className="work-schedule-meta">{t('filesAtOnce')}</p>
                    <ScheduleFiles shared={shared} schedule={schedule} onChanged={onChanged} onBusy={setFiling} />
                  </div>
                )
              )}
              <Field label={t('links')} htmlFor={ids.links} error={errorOf('links')} hint={t('linksHint')}>
                <Textarea
                  id={ids.links}
                  dir="ltr"
                  value={draft.links}
                  rows={2}
                  onChange={(event) => set('links', event.target.value)}
                  data-testid="work-schedule-links"
                />
              </Field>
            </>,
          )}
        </div>
      </form>
    </SideSheet>
  );
}

/** "The workflow's agent. The project's workflow.", or the agent and the workflow chosen. */
function AgentWords({ draft, profile, workflow }: { draft: ScheduleDraft; profile: RecipeOption | null; workflow: string | null }) {
  const t = useTranslations('work.schedules.form');
  const agent = draft.provider ? [profile?.name ?? draft.provider, draft.model, draft.effort].filter(Boolean).join(', ') : t('workflowAgent');
  const followed = draft.workflowId === '' ? t('ofProject') : t('workflowNamed', { name: workflow ?? `#${draft.workflowId}` });
  return <>{t('agentAndWorkflow', { agent, workflow: followed })}</>;
}

/** Where the work of each task goes, as the service does it. */
function BranchWords({ draft }: { draft: ScheduleDraft }) {
  const t = useTranslations('work.schedules.form');
  const code = (branch: ReactNode) => <Ltr className="work-schedule-branch">{branch}</Ltr>;
  const from = draft.newFrom.trim();
  const target = draft.target.trim();
  if (!draft.lands) return <>{t('landsNot')}</>;
  if (draft.newBranch) return <>{from ? t.rich('landsNewFrom', { branch: from, code }) : t('landsNew')}</>;
  return <>{target ? t.rich('landsOn', { branch: target, code }) : t('landsDefault')}</>;
}

function FilesWords({ files, links }: { files: number; links: number }) {
  const t = useTranslations('work.schedules.form');
  const tCommon = useTranslations('common');
  const parts = [files > 0 ? t('filesCount', { count: files }) : null, links > 0 ? t('linksCount', { count: links }) : null].filter(Boolean);
  return <>{parts.length > 0 ? parts.join(', ') : tCommon('none')}</>;
}
