'use client';

/**
 * Organization › Access › Sandbox policy: the floor of the hosts that the agents'
 * sandboxes of every workspace of the organization may reach. Blocked hosts (no level
 * allows them), the boundary (when it is not empty, a workspace allows only hosts inside
 * it), hosts allowed in every sandbox, whether an agent may ask for another host, and
 * whether an agent may run directly as its user on the user's own enrolled machine (direct
 * mode: off by default; each change is in the activity log). Its owners and admins change it; the page is "not offered" when the organization does
 * not offer agent sessions (`GET` is a 404).
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useParams } from 'next/navigation';
import { ShieldCheck } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { Loading, Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { AllowedListEditor, PatternListEditor } from '@/components/sandbox-policy/host-lists';
import { isApiError } from '@/lib/agent-sessions/api';
import {
  createSandboxPolicyApi,
  draftChanged,
  draftOf,
  saveErrorMessage,
  savedSummary,
  type PolicyDraft,
  type PolicyRead,
  type SandboxPolicyApi,
} from '@/lib/agent-sessions/sandbox-policy';
import { authFetch } from '@/stores/auth';
import '@/components/sandbox-policy/sandbox-policy.css';

type Status = 'loading' | 'ready' | 'not_offered' | 'forbidden' | 'error';

export function OrgSandboxPolicy({ orgId, api }: { orgId: string; api: SandboxPolicyApi }) {
  const [status, setStatus] = useState<Status>('loading');
  const [read, setRead] = useState<PolicyRead | null>(null);
  const [draft, setDraft] = useState<PolicyDraft | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const answer = await api.organization(orgId, signal);
        setRead(answer);
        setDraft(draftOf(answer.policy));
        setStatus('ready');
      } catch (err) {
        if (signal?.aborted) return;
        if (isApiError(err, 'not_found')) setStatus('not_offered');
        else if (isApiError(err, 'forbidden')) setStatus('forbidden');
        else setStatus('error');
      }
    },
    [api, orgId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const changed = useMemo(() => !!read && !!draft && draftChanged(draft, read.policy), [read, draft]);
  const editable = read?.rights.update === true;

  const save = async () => {
    if (!read || !draft) return;
    setSaving(true);
    setError(null);
    try {
      const saved = await api.saveOrganization(orgId, { ...draft, if_version: read.policy.version });
      setRead({ policy: saved.policy, rights: read.rights });
      setDraft(draftOf(saved.policy));
      toast({ tone: 'success', title: savedSummary(saved.sandboxes) });
    } catch (err) {
      setError(saveErrorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const edit = (change: Partial<PolicyDraft>) => setDraft((current) => (current ? { ...current, ...change } : current));

  const header = (
    <PageHeader
      title="Sandbox policy"
      description="The hosts that the agents' sandboxes may reach, in every workspace of this organization. A block wins over every allowed entry."
      actions={
        editable ? (
          <>
            <Button variant="secondary" size="sm" disabled={!changed || saving} onClick={() => read && setDraft(draftOf(read.policy))}>
              Discard
            </Button>
            <Button size="sm" disabled={!changed || saving} onClick={() => void save()} data-testid="sandbox-policy-save">
              {saving && <Spinner size={12} />}
              Save
            </Button>
          </>
        ) : undefined
      }
    />
  );

  if (status === 'loading') return <Loading label="Loading the sandbox policy…" />;
  if (status !== 'ready' || !read || !draft) {
    return (
      <div className="sandbox-policy-page">
        {header}
        {status === 'not_offered' ? (
          <EmptyState
            framed
            icon={<ShieldCheck size={24} aria-hidden="true" />}
            title="Agent sessions are not offered in this organization"
            description="Offer the feature in Access › Features to set the hosts that the agents' sandboxes may reach."
          />
        ) : (
          <Notice tone="error">
            {status === 'forbidden' ? 'You may not read the sandbox policy of this organization.' : 'The sandbox policy could not be read.'}
          </Notice>
        )}
      </div>
    );
  }

  return (
    <div className="sandbox-policy-page" data-testid="org-sandbox-policy">
      {header}
      {!editable && <Notice>You can read this policy. Only the organization's admins change it.</Notice>}
      {error && <Notice tone="error">{error}</Notice>}

      <Card title="Blocked hosts" description="No sandbox reaches them. No workspace or approval allows them.">
        <PatternListEditor
          testId="sandbox-policy-blocked"
          entries={draft.blocked}
          onChange={(blocked) => edit({ blocked })}
          readOnly={!editable}
          emptyText="No host is blocked."
          addLabel="Block a host"
        />
      </Card>

      <Card
        title="Boundary"
        description="When the boundary has entries, a workspace allows only hosts inside it, and an approval too. Empty: no boundary."
      >
        <PatternListEditor
          testId="sandbox-policy-boundary"
          entries={draft.may_allow}
          onChange={(may_allow) => edit({ may_allow })}
          readOnly={!editable}
          emptyText="No boundary: a workspace may allow any host that is not blocked."
          addLabel="Add to the boundary"
        />
      </Card>

      <Card title="Allowed hosts" description="Every sandbox of the organization reaches them, unless a level blocks them.">
        <AllowedListEditor
          testId="sandbox-policy-allowed"
          entries={draft.allowed}
          onChange={(allowed) => edit({ allowed })}
          readOnly={!editable}
          emptyText="No host is allowed at the organization."
        />
      </Card>

      <Card title="Access requests">
        <Checkbox
          checked={draft.access_requests}
          disabled={!editable}
          onCheckedChange={(access_requests) => edit({ access_requests })}
          label="An agent may ask for a host that its sandbox denies. An approver answers. Off: the sandbox refuses at once."
          data-testid="sandbox-policy-access-requests"
        />
      </Card>

      <Card
        title="Enrolled machines"
        description="A person can run an agent session on their own machine (Account › Machines). The agent runs in a sandbox on that machine, with this policy."
      >
        <Checkbox
          checked={draft.direct_on_machines}
          disabled={!editable}
          onCheckedChange={(direct_on_machines) => edit({ direct_on_machines })}
          label="Allow direct mode: an agent may run directly as its user, with no sandbox. The machine's node must allow it too (abi-node up --allow-direct), and the person asks for it when the session starts."
          data-testid="sandbox-policy-direct-mode"
        />
        {draft.direct_on_machines && (
          <Notice tone="warning">
            In direct mode the agent has the user's files and logins on that machine, and this policy does not apply. Each direct start is in the activity log.
          </Notice>
        )}
      </Card>
    </div>
  );
}

export default function OrgSandboxPolicyPage() {
  const orgId = useParams().orgId as string;
  const api = useMemo(() => createSandboxPolicyApi(authFetch), []);
  return <OrgSandboxPolicy key={orgId} orgId={orgId} api={api} />;
}
