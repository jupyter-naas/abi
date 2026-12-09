'use client';

/**
 * Start an agent session: a profile (the ones the person may use here), where it runs
 * ("Run on": ABI, or one of the person's online enrolled machines, and there "directly as
 * you" when the organization and the machine's node allow it), an optional repository and
 * branch to clone into the session's sandbox on ABI, what the agent runs on there ("Runs on":
 * the person's order, one of their own logins by name, or the organisation key, when the
 * profile takes a login and the platform offers own logins), an optional title and the first
 * prompt.
 * Start opens the session page at once: it shows `starting` until the agent is ready.
 */
import { useEffect, useId, useMemo, useState } from 'react';
import { Play } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Checkbox } from '@/components/ui/checkbox';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Loading, Spinner } from '@/components/ui/spinner';
import { isApiError, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import { BY_ORDER, credentialChoices, credentialToSend } from '@/lib/agent-sessions/credential';
import { listLogins, type LoginList } from '@/lib/agent-logins';
import { useLoginsOffered } from '@/hooks/use-logins-offered';
import { ON_ABI, directOffered, directUnavailableReason, runOnChoices } from '@/lib/agent-sessions/run-on';
import type { AgentProfile, AgentSession, BranchItem, RepoItem } from '@/lib/agent-sessions/types';
import type { Machine } from '@/lib/machines';
import './agent-session.css';

/** The fields the form shows: a 422 for another field shows above the form. */
const FORM_FIELDS = new Set(['profile_id', 'machine_id', 'direct', 'repository', 'branch', 'credential', 'title', 'prompt']);

export function StartSessionForm({
  workspaceId,
  api,
  onStarted,
}: {
  workspaceId: string;
  api: AgentSessionsApi;
  onStarted: (session: AgentSession) => void;
}) {
  const ids = {
    profile: useId(),
    runOn: useId(),
    repo: useId(),
    branch: useId(),
    credential: useId(),
    title: useId(),
    prompt: useId(),
  };
  const [profiles, setProfiles] = useState<AgentProfile[] | null>(null);
  const [profilesError, setProfilesError] = useState<string | null>(null);
  const [repos, setRepos] = useState<RepoItem[]>([]);
  const [branches, setBranches] = useState<BranchItem[] | null>(null);
  const [profileId, setProfileId] = useState('');
  // The person's machines (none when the platform offers none), and the organization's switch.
  const [machines, setMachines] = useState<Machine[]>([]);
  const [orgAllowsDirect, setOrgAllowsDirect] = useState(false);
  const [machineId, setMachineId] = useState(ON_ABI);
  const [direct, setDirect] = useState(false);
  const [repoId, setRepoId] = useState('');
  const [branch, setBranch] = useState('');
  // The person's own logins (Account › Logins), when the platform offers them.
  const loginsOffered = useLoginsOffered();
  const [logins, setLogins] = useState<LoginList | null>(null);
  const [credential, setCredential] = useState(BY_ORDER);
  const [title, setTitle] = useState('');
  const [prompt, setPrompt] = useState('');
  const [starting, setStarting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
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
        if (!controller.signal.aborted) setProfilesError(err instanceof Error ? err.message : 'The profiles could not be read');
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
      () => undefined,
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
    setBranch('');
    if (!repoId) return;
    const controller = new AbortController();
    api.branches(workspaceId, repoId, controller.signal).then(
      (items) => {
        if (controller.signal.aborted) return;
        setBranches(items);
        const preferred = repos.find((r) => r.repo_id === repoId)?.default_branch;
        const pick = items.find((b) => b.name === preferred) ?? items[0];
        setBranch(pick?.name ?? preferred ?? '');
      },
      () => {
        if (!controller.signal.aborted) setBranches([]);
      },
    );
    return () => controller.abort();
  }, [api, repoId, repos, workspaceId]);

  const usableProfiles = useMemo(() => (profiles ?? []).filter((p) => p.usable), [profiles]);
  const selected = usableProfiles.find((p) => p.id === profileId);
  const runOn = useMemo(() => runOnChoices(machines), [machines]);
  const machine = machines.find((m) => m.id === machineId);
  const canDirect = directOffered(machine, orgAllowsDirect);
  const directReason = directUnavailableReason(machine, orgAllowsDirect);
  const credentials = useMemo(() => credentialChoices(selected, logins, machineId === ON_ABI), [selected, logins, machineId]);
  const pickRunOn = (value: string) => {
    setMachineId(value);
    setDirect(false);
    // A repository is cloned into a sandbox of ABI only.
    if (value !== ON_ABI) setRepoId('');
  };

  const start = async () => {
    if (!profileId || starting) return;
    setStarting(true);
    setFormError(null);
    setFieldError(null);
    try {
      const session = await api.start({
        workspace_id: workspaceId,
        profile_id: profileId,
        title: title.trim() || undefined,
        prompt: prompt.trim() || undefined,
        repository: repoId || undefined,
        branch: repoId && branch ? branch : undefined,
        machine_id: machineId || undefined,
        direct: machineId && canDirect && direct ? true : undefined,
        credential: credentialToSend(credential, credentials),
      });
      onStarted(session);
    } catch (err) {
      if (isApiError(err) && err.field && FORM_FIELDS.has(err.field)) setFieldError({ field: err.field, message: err.message });
      else if (isApiError(err) && err.field) setFormError(`${err.field}: ${err.message}`);
      else setFormError(isApiError(err) ? err.message : 'The session did not start');
      setStarting(false);
    }
  };

  if (profiles === null && !profilesError) return <Loading label="Loading the profiles…" />;

  const errorOf = (field: string) => (fieldError?.field === field ? fieldError.message : undefined);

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
        <Notice tone="warning">No agent profile is available to you in this workspace. Ask a workspace admin.</Notice>
      )}
      <Field
        label="Profile"
        htmlFor={ids.profile}
        error={errorOf('profile_id')}
        hint={selected ? selected.description || `${selected.program} · ${selected.model}` : undefined}
      >
        <Select id={ids.profile} value={profileId} onChange={(e) => setProfileId(e.target.value)} required data-testid="agent-session-profile">
          <option value="">Choose a profile…</option>
          {usableProfiles.map((p) => (
            <option key={p.id} value={p.id} disabled={!p.model_offered}>
              {p.name}
              {p.model_offered ? '' : ' (model not offered here)'}
            </option>
          ))}
        </Select>
      </Field>
      {runOn.length > 1 && (
        <Field
          label="Run on"
          htmlFor={ids.runOn}
          error={errorOf('machine_id') ?? errorOf('direct')}
          hint={machine ? directReason ?? 'In a sandbox on your machine, unless you choose to run directly as you.' : undefined}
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
        <Checkbox
          checked={direct}
          onCheckedChange={setDirect}
          label="Run directly as you on this machine, with no sandbox: the agent has your files and logins there."
          data-testid="agent-session-direct"
        />
      )}
      {repos.length > 0 && machineId === ON_ABI && (
        <div className="agent-session-start-row">
          <Field label="Repository (optional)" htmlFor={ids.repo} error={errorOf('repository')} hint="Cloned into the session's sandbox">
            <Select id={ids.repo} value={repoId} onChange={(e) => setRepoId(e.target.value)}>
              <option value="">None</option>
              {repos.map((r) => (
                <option key={r.repo_id} value={r.repo_id}>
                  {r.repo_id}
                </option>
              ))}
            </Select>
          </Field>
          {repoId && (
            <Field label="Branch" htmlFor={ids.branch} error={errorOf('branch')}>
              <Select id={ids.branch} value={branch} onChange={(e) => setBranch(e.target.value)} disabled={branches === null}>
                {branches === null && <option value="">Loading…</option>}
                {(branches ?? []).map((b) => (
                  <option key={b.name} value={b.name}>
                    {b.name}
                  </option>
                ))}
              </Select>
            </Field>
          )}
        </div>
      )}
      {credentials.length > 0 && (
        <Field
          label="Runs on"
          htmlFor={ids.credential}
          error={errorOf('credential')}
          hint="Your own login stays out of the agent's sandbox: the sandbox sees a placeholder only."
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
      <Field label="Title (optional)" htmlFor={ids.title} error={errorOf('title')}>
        <Input id={ids.title} value={title} maxLength={512} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <Field label="First prompt" htmlFor={ids.prompt} error={errorOf('prompt')} hint="Optional: you can also write it once the agent is ready">
        <Textarea
          id={ids.prompt}
          rows={5}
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
      {formError && <Notice tone="error">{formError}</Notice>}
      <div className="agent-session-start-actions">
        <Button type="submit" disabled={!profileId || starting} data-testid="agent-session-start">
          {starting ? <Spinner size={14} /> : <Play size={14} aria-hidden="true" />}
          Start
        </Button>
      </div>
    </form>
  );
}
