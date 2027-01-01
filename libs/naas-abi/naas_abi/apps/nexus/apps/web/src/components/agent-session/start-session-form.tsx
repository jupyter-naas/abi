'use client';

/**
 * Start an agent session: what the agent must do comes first, then the choices, two in a row. The
 * agent (the profiles the person may use here), what it runs on ("Runs on": the person's order, one of
 * their own logins by name, or the organisation key, when the profile takes a login and the platform
 * offers own logins), an optional repository and branch to clone into the session's sandbox, where it
 * runs (here, or on one of the person's online enrolled machines, and there "directly as me" when the
 * organization and the machine's node allow it), and an optional name: the first words of the text when
 * it is empty. With a repository, the agent works on the branch itself or on a new one cut from it
 * (`work-branch.ts`). `initial` fills the form in: a page of the repository in Code gives its
 * repository, which then is fixed, and its branch; a link of the chat gives a first prompt too.
 * The person reads the form and presses Start: nothing starts by itself.
 * Start opens the session page at once: it shows `starting` until the agent is ready.
 */
import { useEffect, useId, useMemo, useState } from 'react';
import Link from 'next/link';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Checkbox } from '@/components/ui/checkbox';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { Spinner } from '@/components/ui/spinner';
import { isApiError, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import { BY_ORDER, credentialChoices, credentialToSend, loginToAdd } from '@/lib/agent-sessions/credential';
import { branchToSend, defaultBranchMode, newBranchName, proposedBranch, type BranchMode } from '@/lib/agent-sessions/work-branch';
import { firstWords } from '@/lib/agent-sessions/list-model';
import { listLogins, type LoginList } from '@/lib/agent-logins';
import { useLoginsOffered } from '@/hooks/use-logins-offered';
import { ON_ABI, directOffered, directUnavailableReason, runOnChoices } from '@/lib/agent-sessions/run-on';
import type { AgentProfile, AgentSession, BranchItem, RepoItem } from '@/lib/agent-sessions/types';
import type { Machine } from '@/lib/machines';
import './agent-session.css';

const NO_REPOS: RepoItem[] = [];

/** As many places to run as buttons; more of them are a menu. */
const PLACES_AS_BUTTONS = 3;

/** The fields the form shows: a 422 for another field shows above the form. */
const FORM_FIELDS = new Set(['profile_id', 'machine_id', 'direct', 'repository', 'branch', 'cut_from', 'credential', 'title', 'prompt']);

export function StartSessionForm({
  workspaceId,
  api,
  onStarted,
  initial,
  listHref,
}: {
  workspaceId: string;
  api: AgentSessionsApi;
  onStarted: (session: AgentSession) => void;
  /** What the form starts with; its repository is fixed. */
  initial?: { repository: string; branch?: string; prompt?: string };
  /** The person's sessions here: where to close one when every place is in use. */
  listHref?: string;
}) {
  const t = useTranslations('agentSessions.start');
  const tCommon = useTranslations('common');
  const ids = {
    profile: useId(),
    runOn: useId(),
    repo: useId(),
    branch: useId(),
    workOn: useId(),
    newBranch: useId(),
    credential: useId(),
    title: useId(),
    prompt: useId(),
  };
  const [profiles, setProfiles] = useState<AgentProfile[] | null>(null);
  const [profilesError, setProfilesError] = useState<string | null>(null);
  // Null until read; empty when there is none, or when they cannot be read.
  const [readRepos, setRepos] = useState<RepoItem[] | null>(null);
  const repos = readRepos ?? NO_REPOS;
  const [branches, setBranches] = useState<BranchItem[] | null>(null);
  const [profileId, setProfileId] = useState('');
  // The person's machines (none when the platform offers none), and the organization's switch.
  const [machines, setMachines] = useState<Machine[]>([]);
  const [orgAllowsDirect, setOrgAllowsDirect] = useState(false);
  const [machineId, setMachineId] = useState(ON_ABI);
  const [direct, setDirect] = useState(false);
  const [repoId, setRepoId] = useState(initial?.repository ?? '');
  const [branchesFailed, setBranchesFailed] = useState(false);
  // The form's proposal until the person picks.
  const [pickedBranch, setPickedBranch] = useState<string | null>(null);
  // Work on the branch, or on a new one from it: the form's proposal until the person picks.
  const [pickedMode, setPickedMode] = useState<BranchMode | null>(null);
  const [newBranch, setNewBranch] = useState(() => newBranchName());
  // The person's own logins (Account › Logins), when the platform offers them.
  const loginsOffered = useLoginsOffered();
  const [logins, setLogins] = useState<LoginList | null>(null);
  const [credential, setCredential] = useState(BY_ORDER);
  const [title, setTitle] = useState('');
  const [prompt, setPrompt] = useState(initial?.prompt ?? '');
  const [starting, setStarting] = useState(false);
  const [formError, setFormError] = useState<{ text: string; full: boolean } | null>(null);
  const [fieldError, setFieldError] = useState<{ field: string; message: string } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    api.profiles(workspaceId, controller.signal).then(
      (result) => {
        if (controller.signal.aborted) return;
        setProfiles(result.items);
        const usable = result.items.filter((p) => p.usable && p.model_offered);
        if (usable.length === 1) setProfileId(usable[0].id);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setProfilesError(err instanceof Error ? err.message : t('profilesFailed'));
      },
    );
    // No machines offered (a 404), or none enrolled: "Run on" is not shown.
    api.machines(controller.signal).then(
      (items) => {
        if (!controller.signal.aborted) setMachines(items);
      },
      () => undefined,
    );
    // Cannot be read: not offered (the start checks it again anyway).
    api.directMode(workspaceId, controller.signal).then(
      (answer) => {
        if (!controller.signal.aborted) setOrgAllowsDirect(answer.organisation_allows === true);
      },
      () => undefined,
    );
    // No forge here, or none the person may read: no repository to pick.
    api.repos(workspaceId, controller.signal).then(
      (items) => {
        if (!controller.signal.aborted) setRepos(items.filter((r) => !r.empty));
      },
      () => {
        if (!controller.signal.aborted) setRepos([]);
      },
    );
    return () => controller.abort();
  }, [api, workspaceId]);

  useEffect(() => {
    if (!loginsOffered) return;
    let live = true;
    // Cannot be read: no choice (the start uses the person's order).
    listLogins().then(
      (list) => {
        if (live) setLogins(list);
      },
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [loginsOffered]);

  useEffect(() => {
    setBranches(null);
    setBranchesFailed(false);
    setPickedBranch(null);
    setPickedMode(null);
    if (!repoId) return;
    const controller = new AbortController();
    api.branches(workspaceId, repoId, controller.signal).then(
      (items) => {
        if (!controller.signal.aborted) setBranches(items);
      },
      () => {
        if (controller.signal.aborted) return;
        setBranches([]);
        setBranchesFailed(true);
      },
    );
    return () => controller.abort();
  }, [api, repoId, workspaceId]);

  const usableProfiles = useMemo(() => (profiles ?? []).filter((p) => p.usable), [profiles]);
  const selected = usableProfiles.find((p) => p.id === profileId);
  const runOn = useMemo(() => runOnChoices(machines), [machines]);
  const machine = machines.find((m) => m.id === machineId);
  const canDirect = directOffered(machine, orgAllowsDirect);
  const directReason = directUnavailableReason(machine, orgAllowsDirect);
  const credentials = useMemo(() => credentialChoices(selected, logins, machineId === ON_ABI), [selected, logins, machineId]);
  const addLogin = loginsOffered ? loginToAdd(selected, logins, machineId === ON_ABI) : null;
  const defaultBranch = repos.find((r) => r.repo_id === repoId)?.default_branch;
  const askedBranch = repoId === initial?.repository ? initial?.branch : undefined;
  const branch = pickedBranch ?? proposedBranch(askedBranch, defaultBranch, readRepos !== null, branches);
  const mode = pickedMode ?? defaultBranchMode(branch, defaultBranch, branches ?? []);
  // Read, and there is none: an empty repository, with nothing to clone.
  const noBranch = Boolean(repoId && branches?.length === 0 && !branchesFailed);
  const onNewBranch = Boolean(repoId && branch && !noBranch && readRepos !== null && mode === 'new');
  const branchTaken = onNewBranch && (branches ?? []).some((b) => b.name === newBranch.trim());
  // A branch asked for that is not there any more: said, and the default one is picked.
  const branchGone = Boolean(askedBranch && branches?.length && !branches.some((b) => b.name === askedBranch));
  const ready =
    Boolean(profileId) &&
    addLogin !== 'required' &&
    // The clone needs its branch, and the default branch says whether to work on it: not before both are read.
    (!repoId || (readRepos !== null && branches !== null && !noBranch && Boolean(branch))) &&
    (!onNewBranch || (Boolean(newBranch.trim()) && !branchTaken));
  const pickRunOn = (value: string) => {
    setMachineId(value);
    setDirect(false);
    // A repository is cloned into a sandbox of ABI only.
    if (value !== ON_ABI) setRepoId('');
  };

  const start = async () => {
    if (!ready || starting) return;
    setStarting(true);
    setFormError(null);
    setFieldError(null);
    try {
      const session = await api.start({
        workspace_id: workspaceId,
        profile_id: profileId,
        title: title.trim() || firstWords(prompt) || undefined,
        prompt: prompt.trim() || undefined,
        repository: repoId || undefined,
        ...(repoId ? branchToSend(mode, branch, newBranch) : {}),
        machine_id: machineId || undefined,
        direct: machineId && canDirect && direct ? true : undefined,
        credential: credentialToSend(credential, credentials),
      });
      onStarted(session);
    } catch (err) {
      if (isApiError(err) && err.field && FORM_FIELDS.has(err.field)) setFieldError({ field: err.field, message: err.message });
      else if (isApiError(err) && err.field) setFormError({ text: `${err.field}: ${err.message}`, full: false });
      else setFormError({ text: isApiError(err) ? err.message : t('notStarted'), full: isApiError(err, 'capacity') });
      setStarting(false);
    }
  };

  if (profiles === null && !profilesError) {
    return (
      <SkeletonGroup label={t('loadingProfiles')} className="agent-session-start">
        <Skeleton className="h-32" />
        <Skeleton className="h-9" />
        <Skeleton className="h-9 w-1/2" />
      </SkeletonGroup>
    );
  }

  const errorOf = (field: string) => (fieldError?.field === field ? fieldError.message : undefined);
  const placeError = errorOf('machine_id') ?? errorOf('direct');

  return (
    <form
      className="agent-session-start"
      onSubmit={(e) => {
        e.preventDefault();
        void start();
      }}
    >
      {profilesError && <Notice tone="error">{profilesError}</Notice>}
      {profiles !== null && usableProfiles.length === 0 && (
        <Notice tone="warning">{t('noProfile')}</Notice>
      )}
      <Field label={t('ask')} htmlFor={ids.prompt} error={errorOf('prompt')} hint={t('askHint')}>
        <Textarea
          id={ids.prompt}
          rows={5}
          className="agent-session-start-text"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
              e.preventDefault();
              void start();
            }
          }}
          data-testid="agent-session-first-prompt"
        />
      </Field>
      <div className="agent-session-start-row">
        <Field
          label={t('agent')}
          htmlFor={ids.profile}
          error={errorOf('profile_id')}
          hint={selected ? selected.description || `${selected.program} · ${selected.model}` : undefined}
        >
          <Select id={ids.profile} value={profileId} onChange={(e) => setProfileId(e.target.value)} required data-testid="agent-session-profile">
            <option value="">{t('chooseProfile')}</option>
            {usableProfiles.map((p) => (
              <option key={p.id} value={p.id} disabled={!p.model_offered}>
                {p.model_offered ? p.name : t('modelNotOffered', { name: p.name })}
              </option>
            ))}
          </Select>
        </Field>
        {credentials.length > 0 && (
          <Field
            label={t('runsOn')}
            htmlFor={ids.credential}
            error={errorOf('credential')}
            hint={t('runsOnHint')}
          >
            <Select
              id={ids.credential}
              value={credentials.some((c) => c.value === credential) ? credential : BY_ORDER}
              onChange={(e) => setCredential(e.target.value)}
              data-testid="agent-session-credential"
            >
              {credentials.map((choice) => (
                <option key={choice.value || 'order'} value={choice.value} disabled={choice.disabled}>
                  {choice.label}
                </option>
              ))}
            </Select>
          </Field>
        )}
      </div>
      {addLogin && (
        <Notice tone={addLogin === 'required' ? 'warning' : 'info'}>
          <span data-testid="agent-session-add-login" data-required={addLogin === 'required' ? '' : undefined}>
            {addLogin === 'required' ? t('loginRequired') : t('loginMissing')}{' '}
            <Link href="/account/logins" className="agent-session-link">
              {t('addLogin')}
            </Link>
          </span>
        </Notice>
      )}
      {(repos.length > 0 || initial) && machineId === ON_ABI && (
        <div className="agent-session-start-row">
          <Field
            label={t('repository')}
            htmlFor={ids.repo}
            error={errorOf('repository')}
            hint={t('repositoryHint')}
          >
            <Select
              id={ids.repo}
              value={repoId}
              onChange={(e) => setRepoId(e.target.value)}
              disabled={Boolean(initial)}
              data-testid="agent-session-repository"
            >
              {!initial && <option value="">{tCommon('none')}</option>}
              {initial && !repos.some((r) => r.repo_id === repoId) && <option value={repoId}>{repoId}</option>}
              {repos.map((r) => (
                <option key={r.repo_id} value={r.repo_id}>
                  {r.repo_id}
                </option>
              ))}
            </Select>
          </Field>
          {repoId && (
            <Field
              label={t('branch')}
              htmlFor={ids.branch}
              error={onNewBranch ? undefined : errorOf('branch')}
              hint={
                noBranch
                  ? t('noBranch')
                  : branchGone
                    ? t('branchGone', { branch: askedBranch ?? '' })
                    : branchesFailed && readRepos !== null && !branch
                      ? t('branchesFailed')
                      : undefined
              }
            >
              <Select
                id={ids.branch}
                value={branch}
                onChange={(e) => {
                  setPickedBranch(e.target.value);
                  setPickedMode(null);
                }}
                disabled={branches === null}
                data-testid="agent-session-branch-from"
              >
                {(branches === null || readRepos === null) && !branch && <option value="">{tCommon('loading')}</option>}
                {branches?.length === 0 && branch && <option value={branch}>{branch}</option>}
                {(branches ?? []).map((b) => (
                  <option key={b.name} value={b.name}>
                    {b.name}
                  </option>
                ))}
              </Select>
            </Field>
          )}
          {repoId && branch && !noBranch && readRepos !== null && (
            <Field label={t('workOn')} htmlFor={ids.workOn} hint={mode === 'new' ? t('newBranchHint') : t('sameBranchHint')}>
              <Select
                id={ids.workOn}
                value={mode}
                onChange={(e) => setPickedMode(e.target.value as BranchMode)}
                data-testid="agent-session-work-on"
              >
                <option value="new">{t('workOnNew', { branch })}</option>
                <option value="same">{t('workOnSame', { branch })}</option>
              </Select>
            </Field>
          )}
          {onNewBranch && (
            <Field
              label={t('newBranch')}
              htmlFor={ids.newBranch}
              error={branchTaken ? t('branchTaken') : errorOf('branch') ?? errorOf('cut_from')}
            >
              <Input
                id={ids.newBranch}
                value={newBranch}
                maxLength={200}
                dir="ltr"
                spellCheck={false}
                autoCapitalize="none"
                onChange={(e) => setNewBranch(e.target.value)}
                data-testid="agent-session-new-branch"
              />
            </Field>
          )}
        </div>
      )}
      {runOn.length > 1 && !initial && runOn.length <= PLACES_AS_BUTTONS && (
        <fieldset className="agent-session-places" data-testid="agent-session-run-on">
          <legend>{t('runOn')}</legend>
          <div>
            {runOn.map((choice) => (
              <label key={choice.value || 'abi'} data-chosen={choice.value === machineId ? '' : undefined}>
                <input type="radio" name={ids.runOn} value={choice.value} checked={choice.value === machineId} disabled={choice.disabled} onChange={() => pickRunOn(choice.value)} />
                {choice.label}
              </label>
            ))}
          </div>
          {placeError ? <p role="alert" className="text-xs text-destructive">{placeError}</p> : machine && <p className="text-xs text-muted-foreground">{directReason ?? t('sandboxHint')}</p>}
        </fieldset>
      )}
      {runOn.length > PLACES_AS_BUTTONS && !initial && (
        <Field
          label={t('runOn')}
          htmlFor={ids.runOn}
          error={placeError}
          hint={machine ? directReason ?? t('sandboxHint') : undefined}
        >
          <Select id={ids.runOn} value={machineId} onChange={(e) => pickRunOn(e.target.value)} data-testid="agent-session-run-on">
            {runOn.map((choice) => (
              <option key={choice.value || 'abi'} value={choice.value} disabled={choice.disabled}>
                {choice.label}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {canDirect && (
        <div>
          <Checkbox checked={direct} onCheckedChange={setDirect} label={t('direct')} aria-describedby={`${ids.runOn}-direct`} data-testid="agent-session-direct" />
          <p id={`${ids.runOn}-direct`} className="mt-1 text-xs text-muted-foreground">
            {t('directHint')}
          </p>
        </div>
      )}
      <Field label={<>{t('name')} <span className="font-normal text-muted-foreground">{t('optional')}</span></>} htmlFor={ids.title} error={errorOf('title')}>
        <Input id={ids.title} value={title} maxLength={512} placeholder={t('namePlaceholder')} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      {formError && (
        <Notice tone="error">
          {formError.text}
          {formError.full && listHref && (
            <>
              {' '}
              <Link href={listHref} className="agent-session-link">
                {t('yourSessions')}
              </Link>
            </>
          )}
        </Notice>
      )}
      <div className="agent-session-start-actions">
        <Button type="submit" disabled={!ready || starting} data-testid="agent-session-start">
          {starting && <Spinner size={14} />}
          {t('start')}
        </Button>
        <span className="agent-session-start-keys">{t('keys')}</span>
      </div>
    </form>
  );
}
