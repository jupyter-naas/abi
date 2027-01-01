'use client';

/**
 * /workspace/<id>/work/projects/<project>: a project's settings. Who may change it
 * (`UpdateProject`) edits its name, its workflow, where its tasks land (the repository, the
 * default branch, pull requests on or off), and the instructions and the setup command of its
 * agents; everyone else reads the same page as text. Who may delete it (`DeleteProject`) has
 * "Delete the project" at the end: the server refuses it while the project has a task or a
 * schedule, and its words show in the dialog.
 *
 * "Ready to land" beside the form says, for the person who reads, what is missing before a task of
 * the project can land (`lib/work/project-page.ts` decides the lines). It speaks of the saved
 * project, not of the form. The forge protects a branch some seconds after a save, so it has
 * "Check again".
 *
 * A save sends only the changed fields. A 409 reads the project again and keeps the edits; a 422
 * shows the server's words at the field it is about.
 */
import { useCallback, useEffect, useId, useRef, useState, type ComponentProps, type ReactNode } from 'react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import { ChevronRight, ExternalLink, FileQuestion, RefreshCw } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { Header } from '@/components/shell/header';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Ltr } from '@/components/ui/ltr';
import { LoadError, Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { SideSheet } from '@/components/ui/side-sheet';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { StateSign, type SignState } from '@/components/ui/state-sign';
import { toast } from '@/components/ui/toast';
import { useWorkEvents, useWorkspaceWork } from '@/components/work/workspace-work';
import { errorMessage, isWorkError } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import {
  PROTECTION_READS_MS,
  TEXT_LIMITS,
  awaitsProtection,
  characters,
  chooseRepository,
  forgeSilent,
  projectChanges,
  projectForm,
  readyLines,
  refusedField,
  repositoryOf,
  sameRepository,
  tooLong,
  type ProjectEdits,
  type ProjectField,
  type ProjectForm,
  type ProjectText,
  type Read,
  type ReadyLine,
  type ReadyState,
} from '@/lib/work/project-page';
import { may, type Project, type RepositoryBranches, type RepositoryList, type RepositoryOption, type Workflow } from '@/lib/work/types';
import { workPath, workProjectsPath, workSchedulesPath } from '../../lib/work-route';
import { projectWriteError } from '../projects';
import '../../work.css';
import './project.css';

const LOADING = { state: 'loading' } as const;
const NO_EDITS: ProjectEdits = {};

/**
 * What `read` gave last for `key` (null: nothing to read), again at each `turn`. The last answer
 * stays while it is read again; a failure replaces it: an old answer must not say that all is well.
 */
function useRead<T>(key: string | null, turn: number, read: (signal: AbortSignal) => Promise<T>): Read<T> {
  const [held, setHeld] = useState<{ key: string | null; read: Read<T> }>({ key: null, read: LOADING });
  const latest = useRef(read);
  latest.current = read;
  useEffect(() => {
    if (key === null) return;
    const controller = new AbortController();
    const hold = (next: Read<T>) => {
      if (!controller.signal.aborted) setHeld({ key, read: next });
    };
    latest.current(controller.signal).then(
      (value) => hold({ state: 'read', value }),
      (err: unknown) => hold({ state: isWorkError(err, 'not_found') ? 'gone' : 'failed' }),
    );
    return () => controller.abort();
  }, [key, turn]);
  return held.key === key ? held.read : LOADING;
}

export default function WorkProjectRoute() {
  const t = useTranslations('work.projects');
  const tWork = useTranslations('work');
  const { projectId: raw } = useParams<{ projectId: string }>();
  const projectId = /^[1-9][0-9]{0,15}$/.test(raw ?? '') ? Number(raw) : null;
  const shared = useWorkspaceWork();
  const router = useRouter();
  const [project, setProject] = useState<Project | null>(null);
  const [error, setError] = useState<{ text: string; gone: boolean } | null>(null);
  const [turn, setTurn] = useState(0);
  const [reads, setReads] = useState(0);
  // Everything, the forge's answers too; a change of the board reads the project alone.
  const again = useCallback(() => setTurn((n) => n + 1), []);
  const api = shared?.api ?? null;
  const workspaceId = shared?.workspaceId ?? null;
  // The project this page deletes now: a read that finds it gone leaves the answer to the delete.
  const deleting = useRef<number | null>(null);
  const shown = useRef<number | null>(null);
  useEffect(() => {
    shown.current = projectId;
    return () => {
      shown.current = null;
    };
  }, [projectId]);

  useEffect(() => {
    setProject(null);
    setError(null);
  }, [projectId, workspaceId]);

  useEffect(() => {
    if (!api || !workspaceId || projectId === null) return;
    const controller = new AbortController();
    api.project(projectId, controller.signal).then(
      (read) => {
        if (controller.signal.aborted) return;
        // Another workspace's: its page is there, with its workflows and its repositories.
        if (read.workspace_id !== workspaceId) {
          setError({ text: '', gone: true });
          return;
        }
        setProject((kept) => (kept && kept.id === read.id && kept.version > read.version ? kept : read));
        setError(null);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        if (deleting.current === projectId && isWorkError(err, 'not_found')) return;
        setError({ text: errorMessage(err), gone: isWorkError(err, 'not_found') || isWorkError(err, 'forbidden') });
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, projectId, turn, reads]);

  const version = project?.version;
  const awaits = awaitsProtection(project);
  useEffect(() => {
    if (!awaits) return;
    const timers = PROTECTION_READS_MS.map((ms) => window.setTimeout(() => setReads((n) => n + 1), ms));
    return () => timers.forEach((timer) => window.clearTimeout(timer));
  }, [awaits, version, turn]);

  useWorkEvents((event) => {
    if (event.type === 'sync' || readsOf(event.change).projects) setReads((n) => n + 1);
  });

  if (!shared) return null;

  /** Deletes the project, then opens the projects. Throws a refusal; one gone already is no refusal. */
  const remove = async (target: Project) => {
    deleting.current = target.id;
    try {
      let gone = false;
      try {
        await shared.api.deleteProject(target.id);
      } catch (err) {
        if (!isWorkError(err, 'not_found')) throw err;
        gone = true;
      }
      shared.forgetProject(target.id);
      toast({ tone: gone ? 'info' : 'success', title: gone ? t('errors.gone') : t('delete.done'), detail: target.name });
      // In place of this page: Back does not open a project that is gone. Not for who left meanwhile.
      if (shown.current === target.id) router.replace(workProjectsPath(shared.workspaceId));
    } catch (err) {
      deleting.current = null;
      throw err;
    }
  };

  return (
    <div className="work-page" data-testid="work-project">
      <Header title={tWork('board.title')} subtitle={project?.name ?? t('title')} />
      {projectId === null || error?.gone ? (
        <EmptyState
          className="work-project-gone"
          icon={<FileQuestion size={28} aria-hidden="true" />}
          title={t('notHere')}
          description={t('notHereDetail')}
        />
      ) : project ? (
        <ProjectSettings
          key={project.id}
          project={project}
          problem={error?.text ?? null}
          turn={turn}
          onStored={(stored) => {
            setProject(stored);
            shared.noteProject(stored);
            again();
          }}
          onDelete={() => remove(project)}
          onAgain={again}
        />
      ) : error ? (
        <div className="work-page-body">
          <LoadError onRetry={again}>{error.text}</LoadError>
        </div>
      ) : (
        <ProjectSkeleton label={t('loadingOne')} />
      )}
    </div>
  );
}

function ProjectSkeleton({ label }: { label: string }) {
  return (
    <SkeletonGroup label={label} className="work-project-body">
      <div className="work-project-form">
        {[0, 1, 2].map((section) => (
          <div key={section} className="work-project-section">
            <Skeleton className="w-24" />
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-9 w-full" />
          </div>
        ))}
      </div>
    </SkeletonGroup>
  );
}

function ProjectSettings({
  project,
  problem,
  turn,
  onStored,
  onDelete,
  onAgain,
}: {
  project: Project;
  /** The last read of the project failed: what it said. */
  problem: string | null;
  turn: number;
  onStored: (project: Project) => void;
  /** Deletes the project and leaves the page; rejects with the server's refusal. */
  onDelete: () => Promise<void>;
  onAgain: () => void;
}) {
  const t = useTranslations('work.projects');
  const tCommon = useTranslations('common');
  const shared = useWorkspaceWork();
  const [draft, setEdits] = useState<ProjectEdits>({});
  const [saving, setSaving] = useState(false);
  const [refused, setRefused] = useState<{ field: ProjectField | null; text: string } | null>(null);
  const editor = may(project.allowed, 'UpdateProject');
  // Who lost the right during an edit reads the stored project, not what they did not save.
  const edits = editor ? draft : NO_EDITS;
  const form = projectForm(project, edits);
  const changes = projectChanges(project, edits);
  const dirty = Object.keys(changes).length > 0;
  const stored = project.repository ?? '';
  const api = shared?.api;
  const workspaceId = project.workspace_id;

  const branchesOf = (repository: string) => (signal: AbortSignal) => api!.repositoryBranches(workspaceId, repository, signal);
  const repositories = useRead(api ? workspaceId : null, turn, (signal) => api!.repositories(workspaceId, signal));
  const landing = useRead(api && stored ? stored : null, turn, branchesOf(stored));
  // The branches of the repository chosen in the form, when it is another one.
  const other = !sameRepository(form.repository, stored) && form.repository !== '';
  const chosen = useRead(api && other ? form.repository : null, turn, branchesOf(form.repository));
  const allowed = useRead(api ? `${project.id} ${stored}` : null, turn, async (signal) => {
    const board = await api!.board(workspaceId, { projectId: project.id }, signal);
    return board.allowed[String(project.id)] ?? [];
  });

  useEffect(() => {
    if (!dirty) return;
    const onLeave = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener('beforeunload', onLeave);
    return () => window.removeEventListener('beforeunload', onLeave);
  }, [dirty]);

  if (!shared) return null;
  const edit = (next: ProjectEdits) => {
    setEdits(next);
    setRefused(null);
  };
  const long = tooLong(changes);
  const savable = dirty && !saving && form.name.trim() !== '' && long.length === 0;

  const save = async () => {
    if (!savable) return;
    setSaving(true);
    setRefused(null);
    try {
      const saved = await shared.api.updateProject(project.id, changes);
      setEdits({});
      onStored(saved);
      toast.success(t('saved'), saved.name);
    } catch (err) {
      if (isWorkError(err, 'conflict')) {
        setRefused({ field: null, text: t('changedMeanwhile') });
        onAgain();
      } else {
        const said = projectWriteError(err);
        if (isWorkError(err, 'not_found') || isWorkError(err, 'forbidden')) onAgain();
        setRefused({ field: isWorkError(err, 'invalid') ? refusedField(said.field, changes) : null, text: said.text });
      }
    } finally {
      setSaving(false);
    }
  };
  const errorAt = (field: ProjectField) => (refused?.field === field ? refused.text : null);

  return (
    <>
      <PageHeader
        className="work-page-header"
        title={
          <>
            <Link href={workProjectsPath(shared.workspaceId)} className="work-project-crumb">
              {t('title')}
            </Link>
            <ChevronRight size={16} aria-hidden="true" className="work-project-crumb-sign rtl:-scale-x-100" />
            <bdi>{project.name}</bdi>
          </>
        }
        actions={
          editor ? (
            <>
              <Button variant="secondary" onClick={() => edit({})} disabled={!dirty || saving} data-testid="work-project-discard">
                {t('discard')}
              </Button>
              <Button onClick={() => void save()} disabled={!savable} data-testid="work-project-save">
                {saving ? tCommon('saving') : tCommon('save')}
              </Button>
            </>
          ) : undefined
        }
      />
      <div className="work-project-body">
        <form
          className="work-project-form"
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          {problem && <LoadError onRetry={onAgain}>{problem}</LoadError>}
          {refused?.field === null && <Notice tone="error">{refused.text}</Notice>}
          {!editor && <Notice>{t('adminsChange')}</Notice>}
          <GeneralSection
            form={form}
            editor={editor}
            workflows={shared.workflows}
            errorAt={errorAt}
            onEdit={(part) => edit({ ...edits, ...part })}
          />
          <RepositorySection
            form={form}
            editor={editor}
            repositories={repositories}
            branches={form.repository === '' ? null : other ? chosen : landing}
            errorAt={errorAt}
            onRepository={(repository) => edit(chooseRepository(project, edits, repository))}
            onEdit={(part) => edit({ ...edits, ...part })}
            onAgain={onAgain}
          />
          <AgentsSection
            project={project}
            form={form}
            editor={editor}
            long={long}
            errorAt={errorAt}
            onEdit={(part) => edit({ ...edits, ...part })}
          />
          <DeleteSection project={project} onDelete={onDelete} onAgain={onAgain} />
          {/* Enter in a field saves; the button in the header is out of the form. */}
          {editor && <button type="submit" className="sr-only" tabIndex={-1} aria-hidden="true" disabled={!savable} />}
        </form>
        <ReadySheet
          lines={readyLines({ project, editor, repositories, branches: landing, allowed })}
          onAgain={onAgain}
        />
      </div>
    </>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  const id = useId();
  return (
    <section className="work-project-section" aria-labelledby={id}>
      <div className="work-project-section-head">
        <h3 id={id}>{title}</h3>
        {hint && <p>{hint}</p>}
      </div>
      {children}
    </section>
  );
}

/** A field as text: for who may not change it, and what this page does not change. */
function Value({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <dl className="work-project-value">
      <dt>{label}</dt>
      <dd>{children}</dd>
      {hint && <dd className="work-project-value-hint">{hint}</dd>}
    </dl>
  );
}

function GeneralSection({
  form,
  editor,
  workflows,
  errorAt,
  onEdit,
}: {
  form: ProjectForm;
  editor: boolean;
  workflows: Workflow[] | null;
  errorAt: (field: ProjectField) => string | null;
  onEdit: (part: ProjectEdits) => void;
}) {
  const t = useTranslations('work.projects');
  const tCommon = useTranslations('common');
  const nameId = useId();
  const workflowId = useId();
  const standard = workflows?.find((w) => w.default) ?? null;
  const labelOf = (workflow: Workflow) => (workflow.default ? t('default', { name: workflow.name }) : workflow.name);
  const current = workflows?.find((w) => w.id === form.workflowId) ?? (form.workflowId === null ? standard : null);
  if (!editor) {
    return (
      <Section title={t('general')}>
        <Value label={tCommon('name')}>
          <span dir="auto">{form.name}</span>
        </Value>
        <Value label={t('workflow')} hint={t('workflowHint')}>
          <span dir="auto">{current ? labelOf(current) : '—'}</span>
        </Value>
      </Section>
    );
  }
  const listed = form.workflowId !== null && workflows?.some((w) => w.id === form.workflowId);
  return (
    <Section title={t('general')}>
      <Field label={tCommon('name')} htmlFor={nameId} error={form.name.trim() === '' ? t('nameNeeded') : errorAt('name')}>
        <Input
          id={nameId}
          dir="auto"
          value={form.name}
          maxLength={256}
          onChange={(event) => onEdit({ name: event.target.value })}
          aria-invalid={form.name.trim() === '' || errorAt('name') ? true : undefined}
          data-testid="work-project-name"
        />
      </Field>
      <Field label={t('workflow')} htmlFor={workflowId} hint={t('workflowHint')} error={errorAt('workflow_id')}>
        <Select
          id={workflowId}
          value={form.workflowId === null ? '' : String(form.workflowId)}
          disabled={!workflows || workflows.length === 0}
          onChange={(event) => onEdit({ workflowId: Number(event.target.value) })}
          data-testid="work-project-workflow"
        >
          {!listed && <option value={form.workflowId === null ? '' : String(form.workflowId)}>{current ? labelOf(current) : '—'}</option>}
          {(workflows ?? []).map((workflow) => (
            <option key={workflow.id} value={String(workflow.id)}>
              {labelOf(workflow)}
            </option>
          ))}
        </Select>
      </Field>
    </Section>
  );
}

/** `github:acme/app` without its forge, which the label names after it. */
function pathOf(repository: string): string {
  return repository.slice(repository.indexOf(':') + 1);
}

function RepositorySection({
  form,
  editor,
  repositories,
  branches,
  errorAt,
  onRepository,
  onEdit,
  onAgain,
}: {
  form: ProjectForm;
  editor: boolean;
  repositories: Read<RepositoryList>;
  /** Of the repository in the form; null: it names none. */
  branches: Read<RepositoryBranches> | null;
  errorAt: (field: ProjectField) => string | null;
  onRepository: (repository: string) => void;
  onEdit: (part: ProjectEdits) => void;
  onAgain: () => void;
}) {
  const t = useTranslations('work.projects');
  const repositoryId = useId();
  const branchId = useId();
  const pullId = useId();
  const listed = repositoryOf(repositories, form.repository);
  const labelOf = (option: RepositoryOption) =>
    option.forge_label ? t('repositoryOnForge', { repository: pathOf(option.id), forge: option.forge_label }) : pathOf(option.id);
  const defaultName = (branches?.state === 'read' ? branches.value.default_branch : null) ?? listed?.default_branch ?? null;
  const defaultLabel = defaultName ? t('defaultBranchNamed', { branch: defaultName }) : t('defaultBranch');

  if (!editor) {
    return (
      <Section title={t('repository')} hint={t('repositoryHint')}>
        <Value label={t('repository')}>
          {form.repository === '' ? (
            t('noRepositoryLands')
          ) : (
            <RepositoryName text={listed ? labelOf(listed) : form.repository} url={listed?.url ?? null} />
          )}
        </Value>
        <Value label={t('branch')}>{form.branch ? <Ltr>{form.branch}</Ltr> : defaultLabel}</Value>
        <Value label={t('pullRequests')} hint={form.pullRequests ? t('pullRequestsOn') : t('pullRequestsOff')}>
          {form.pullRequests ? t('on') : t('off')}
        </Value>
      </Section>
    );
  }

  const list = repositories.state === 'read' ? repositories.value : null;
  const option = (item: RepositoryOption) => (
    <option key={item.id} value={item.id} disabled={item.empty && !sameRepository(item.id, form.repository)}>
      {item.empty ? t('emptyRepository', { repository: labelOf(item) }) : labelOf(item)}
    </option>
  );
  const own = list?.items.filter((item) => item.in_workspace) ?? [];
  const others = list?.items.filter((item) => !item.in_workspace) ?? [];
  const branchNames = branches?.state === 'read' ? branches.value.items.map((branch) => branch.name) : [];
  const byHand = branches !== null && (branches.state === 'failed' || branches.state === 'gone');
  return (
    <Section title={t('repository')} hint={t('repositoryHint')}>
      <Field
        label={t('repository')}
        htmlFor={repositoryId}
        error={errorAt('repository')}
        hint={
          list && !list.available
            ? t('ready.noForge')
            : list && list.unanswered.length > 0
              ? t('unanswered', { forges: list.unanswered.map((f) => f.label || t('defaultForge')).join(', ') })
              : undefined
        }
      >
        <Select
          id={repositoryId}
          value={listed?.id ?? form.repository}
          onChange={(event) => onRepository(event.target.value)}
          aria-invalid={errorAt('repository') ? true : undefined}
          data-testid="work-project-repository"
        >
          <option value="">{t('noRepositoryLands')}</option>
          {form.repository !== '' && !listed && (
            <option value={form.repository}>
              {list && !forgeSilent(list, form.repository) ? t('notListed', { repository: form.repository }) : form.repository}
            </option>
          )}
          {own.length > 0 && <optgroup label={t('ofWorkspace')}>{own.map(option)}</optgroup>}
          {others.length > 0 && <optgroup label={t('ofOthers')}>{others.map(option)}</optgroup>}
        </Select>
      </Field>
      {(repositories.state === 'failed' || repositories.state === 'gone') && (
        <LoadError onRetry={onAgain}>{t('repositoriesNotRead')}</LoadError>
      )}
      <Field
        label={t('branch')}
        htmlFor={branchId}
        error={errorAt('default_branch')}
        hint={branches === null ? t('branchNeedsRepository') : byHand ? t('branchByHand') : undefined}
      >
        {byHand ? (
          <Input
            id={branchId}
            dir="ltr"
            value={form.branch}
            maxLength={256}
            placeholder={defaultLabel}
            onChange={(event) => onEdit({ branch: event.target.value })}
            aria-invalid={errorAt('default_branch') ? true : undefined}
            data-testid="work-project-branch"
          />
        ) : (
          <Select
            id={branchId}
            value={form.branch}
            disabled={branches === null || branches.state === 'loading'}
            onChange={(event) => onEdit({ branch: event.target.value })}
            aria-invalid={errorAt('default_branch') ? true : undefined}
            data-testid="work-project-branch"
          >
            <option value="">{defaultLabel}</option>
            {form.branch !== '' && !branchNames.includes(form.branch) && (
              <option value={form.branch}>
                {branches?.state === 'read' ? t('branchNotThere', { branch: form.branch }) : form.branch}
              </option>
            )}
            {branchNames.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <div className="work-project-check">
        <Checkbox
          checked={form.pullRequests}
          onCheckedChange={(pullRequests) => onEdit({ pullRequests })}
          label={t('pullRequests')}
          aria-describedby={pullId}
          data-testid="work-project-pull-requests"
        />
        <p id={pullId}>{errorAt('pull_requests') ?? (form.pullRequests ? t('pullRequestsOn') : t('pullRequestsOff'))}</p>
      </div>
    </Section>
  );
}

function RepositoryName({ text, url }: { text: string; url: string | null }) {
  if (!url) return <bdi>{text}</bdi>;
  return (
    <a href={url} target="_blank" rel="noreferrer" className="work-project-link">
      <bdi>{text}</bdi>
      <ExternalLink size={13} aria-hidden="true" />
    </a>
  );
}

/** A text of the project's agents, with its characters and their limit. Past it, nothing is cut. */
function TextField({
  text,
  label,
  hint,
  value,
  sent,
  long,
  error,
  className,
  onChange,
  ...area
}: {
  text: ProjectText;
  label: string;
  hint?: string;
  value: string;
  /** What a save sends of `value`: what is counted. */
  sent: string;
  long: boolean;
  error: string | null;
  className?: string;
  onChange: (value: string) => void;
} & Pick<ComponentProps<'textarea'>, 'dir' | 'rows' | 'spellCheck' | 'autoCapitalize'>) {
  const t = useTranslations('work.projects');
  const id = useId();
  const limit = TEXT_LIMITS[text];
  const said = long ? t('tooLong', { limit }) : error;
  return (
    <div className="work-project-counted">
      <Field label={label} htmlFor={id} hint={hint && <span id={`${id}-hint`}>{hint}</span>} error={said}>
        <Textarea
          id={id}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          className={className}
          aria-invalid={said ? true : undefined}
          aria-describedby={hint && !said ? `${id}-count ${id}-hint` : `${id}-count`}
          data-testid={`work-project-${text}`}
          {...area}
        />
      </Field>
      <p id={`${id}-count`} className="work-project-count" data-long={long || undefined} data-testid={`work-project-${text}-count`}>
        <Ltr>{t('count', { count: characters(sent), limit })}</Ltr>
      </p>
    </div>
  );
}

/** What the project's agents get. The texts above the project's own are not changed here. */
function AgentsSection({
  project,
  form,
  editor,
  long,
  errorAt,
  onEdit,
}: {
  project: Project;
  form: ProjectForm;
  editor: boolean;
  /** The edited texts that are past their limit. */
  long: readonly ProjectText[];
  errorAt: (field: ProjectField) => string | null;
  onEdit: (part: ProjectEdits) => void;
}) {
  const t = useTranslations('work.projects');
  const tCommon = useTranslations('common');
  const added = (on: boolean) => (on ? t('added') : t('notAdded'));
  return (
    <Section title={tCommon('agents')} hint={t('agentsHint')}>
      {editor ? (
        <>
          <p className="work-project-note">{t('noSecrets')}</p>
          <TextField
            text="instructions"
            label={t('instructions')}
            value={form.instructions}
            sent={form.instructions}
            long={long.includes('instructions')}
            error={errorAt('instructions')}
            onChange={(instructions) => onEdit({ instructions })}
            dir="auto"
            rows={10}
          />
        </>
      ) : (
        <Value label={t('instructions')}>
          {project.instructions.trim() ? (
            <div dir="auto" className="work-project-text">
              {project.instructions}
            </div>
          ) : (
            t('nothing')
          )}
        </Value>
      )}
      <Value label={t('workspaceInstructions')}>{added(project.use_workspace)}</Value>
      <Value label={t('organisationInstructions')}>{added(project.use_organisation)}</Value>
      {editor ? (
        <TextField
          text="setup"
          label={t('setup')}
          hint={t('setupHint')}
          value={form.setup}
          sent={form.setup.trim()}
          long={long.includes('setup')}
          error={errorAt('setup')}
          onChange={(setup) => onEdit({ setup })}
          className="work-project-code"
          dir="ltr"
          rows={3}
          spellCheck={false}
          autoCapitalize="off"
        />
      ) : (
        <Value label={t('setup')} hint={t('setupHint')}>
          {project.setup.trim() ? (
            <pre dir="ltr" className="work-project-text work-project-code">
              {project.setup}
            </pre>
          ) : (
            t('nothing')
          )}
        </Value>
      )}
    </Section>
  );
}

/** The delete, for who may: the dialog stays open on a refusal, with the server's words. */
function DeleteSection({ project, onDelete, onAgain }: { project: Project; onDelete: () => Promise<void>; onAgain: () => void }) {
  const t = useTranslations('work.projects.delete');
  const tCommon = useTranslations('common');
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<{ text: string; inUse: boolean } | null>(null);
  // Who loses the right while the dialog is open still reads why the delete was refused.
  if (!may(project.allowed, 'DeleteProject') && !open) return null;

  const confirm = async () => {
    setBusy(true);
    setRefused(null);
    try {
      await onDelete();
    } catch (err) {
      setRefused({ text: errorMessage(err), inUse: isWorkError(err, 'invalid') });
      setBusy(false);
    }
  };
  const close = () => {
    if (busy) return;
    setOpen(false);
    setRefused(null);
    if (refused) onAgain();
  };
  const workspaceId = project.workspace_id;
  return (
    <Section title={t('title')} hint={t('hint')}>
      <Button variant="destructive" className="self-start" onClick={() => setOpen(true)} data-testid="work-project-delete">
        {t('title')}
      </Button>
      <ConfirmDialog
        open={open}
        title={t('confirmTitle', { name: project.name })}
        description={t('detail')}
        confirmLabel={tCommon('delete')}
        busy={busy}
        error={
          refused && (
            <>
              <p dir="auto">{refused.text}</p>
              {refused.inUse && (
                <>
                  <p className="mt-2">{t('look')}</p>
                  <ul className="work-project-uses">
                    <li>
                      <Link href={workPath(workspaceId, { view: 'list', project: project.id })}>{t('tasks')}</Link>
                    </li>
                    <li>
                      <Link href={workPath(workspaceId, { view: 'list', project: project.id, archived: true })}>{t('archived')}</Link>
                    </li>
                    <li>
                      <Link href={workSchedulesPath(workspaceId)}>{t('schedules')}</Link>
                    </li>
                  </ul>
                </>
              )}
            </>
          )
        }
        onConfirm={() => void confirm()}
        onCancel={close}
      />
    </Section>
  );
}

const SIGNS: Record<ReadyState, SignState> = { met: 'done', missing: 'need', unknown: 'wait', loading: 'wait', waits: 'wait' };

function ReadySheet({ lines, onAgain }: { lines: ReadyLine[]; onAgain: () => void }) {
  const t = useTranslations('work.projects');
  const tCommon = useTranslations('common');
  const text = useText();
  const loading = lines.some((line) => line.state === 'loading');
  const signLabel: Record<ReadyState, string> = {
    met: t('ready.met'),
    missing: t('ready.missing'),
    unknown: t('ready.unknown'),
    loading: t('ready.unknown'),
    waits: t('ready.waits'),
  };
  return (
    <SideSheet label={t('ready.title')} testId="work-project-ready" className="work-project-ready w-[min(360px,40%)] self-start phone:static phone:z-auto phone:mx-4 phone:mb-4 phone:w-auto phone:self-stretch phone:border">
      <div className="work-project-ready-head">
        <h3>{t('ready.title')}</h3>
        <Button variant="ghost" size="sm" onClick={onAgain} data-testid="work-project-check-again">
          <RefreshCw size={14} aria-hidden="true" />
          {t('ready.again')}
        </Button>
      </div>
      <ul aria-busy={loading} aria-live="polite">
        {lines.map((line) => (
          <li key={line.id} data-ready={line.id} data-ready-state={line.state}>
            <StateSign state={SIGNS[line.state]} size={16} label={signLabel[line.state]} />
            <div className="work-project-ready-text">
              {line.said && <p dir="auto">{line.said}</p>}
              {line.href ? <RepositoryName text={text(line.text)} url={line.href} /> : <p>{text(line.text)}</p>}
              {line.state === 'unknown' && (
                <Button variant="link" size="sm" className="px-0" onClick={onAgain}>
                  {tCommon('tryAgain')}
                </Button>
              )}
            </div>
          </li>
        ))}
      </ul>
    </SideSheet>
  );
}
