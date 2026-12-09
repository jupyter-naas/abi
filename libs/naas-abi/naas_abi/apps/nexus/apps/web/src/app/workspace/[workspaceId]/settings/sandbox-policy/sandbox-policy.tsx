'use client';

/**
 * Workspace settings › Sandbox policy: the hosts that the agents' sandboxes of this
 * workspace may reach. The workspace's own allowed and blocked hosts (its admins change
 * them), the organization's rules (read only), the entries that a block or the boundary
 * makes inactive, and the access requests of its sandboxes: pending ones to answer, and the
 * recent decisions. The "Needs you" item of an access request links here.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useParams } from 'next/navigation';
import { ShieldCheck } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading, Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { SettingsPageHeader } from '@/components/settings/settings-ui';
import { answeredBy } from '@/components/agent-session/request-cards';
import { AllowedEntryLine, AllowedListEditor, PatternListEditor } from '@/components/sandbox-policy/host-lists';
import { isApiError } from '@/lib/agent-sessions/api';
import {
  createSandboxPolicyApi,
  decisionLabel,
  draftChanged,
  draftOf,
  hostPortLabel,
  inactiveReasonLabel,
  proposedRuleLabel,
  saveErrorMessage,
  draftWithNewEntries,
  savedSummary,
  sourceLabel,
  type AccessRequestRecord,
  type AccessRequestState,
  type AccessScope,
  type EffectivePolicy,
  type PolicyDraft,
  type PolicyRead,
  type SandboxPolicy,
  type SandboxPolicyApi,
} from '@/lib/agent-sessions/sandbox-policy';
import { authFetch, useAuthStore } from '@/stores/auth';
import { useWorkspaceStore } from '@/stores/workspace';
import '@/components/sandbox-policy/sandbox-policy.css';

type Status = 'loading' | 'ready' | 'not_offered' | 'forbidden' | 'error';
/** How many answered requests the page shows. */
const RECENT = 20;
/** How many pending requests a read gives ("Show more" reads the next ones). */
const PENDING_PAGE = 50;
/** The states of an answered request: each is read on its own, so the pending ones never hide
 *  them. */
const DECIDED: AccessRequestState[] = ['approved', 'rejected', 'refused', 'closed'];

function decidedAt(request: AccessRequestRecord): string {
  return request.decided_at ?? request.updated_at ?? request.created_at ?? '';
}

function when(at: string | null): string {
  if (!at) return '';
  const date = new Date(at);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString();
}

function OrganizationRules({ floor, effective }: { floor: SandboxPolicy | null; effective: EffectivePolicy | null }) {
  if (!floor) {
    const rules = (effective?.rules ?? []).filter((rule) => rule.source === 'organization');
    return (
      <div className="sandbox-policy-sections">
        <p className="sandbox-policy-detail">
          You cannot read the organization's sandbox policy. Its blocks and its boundary still apply: an entry that they
          refuse shows under Inactive entries, and a save says why.
        </p>
        <div>
          <h4>Allowed by the organization</h4>
          {rules.length === 0 ? (
            <p className="sandbox-policy-list-empty">None.</p>
          ) : (
            <ul className="sandbox-policy-list-rows">
              {rules.map((rule) => (
                <li key={rule.name} className="sandbox-policy-list-row">
                  <AllowedEntryLine entry={rule} />
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    );
  }
  const none = () => undefined;
  return (
    <div className="sandbox-policy-sections" data-testid="sandbox-policy-floor">
      <div>
        <h4>Blocked hosts</h4>
        <PatternListEditor entries={floor.blocked} onChange={none} readOnly emptyText="None." addLabel="" />
      </div>
      <div>
        <h4>Boundary</h4>
        <PatternListEditor
          entries={floor.may_allow}
          onChange={none}
          readOnly
          emptyText="No boundary: the workspace may allow any host that is not blocked."
          addLabel=""
        />
      </div>
      <div>
        <h4>Allowed hosts</h4>
        <AllowedListEditor entries={floor.allowed} onChange={none} readOnly emptyText="None." />
      </div>
      <p className="sandbox-policy-detail">
        Access requests: {floor.access_requests ? 'on (an agent may ask for another host)' : 'off (the sandbox refuses at once)'}
      </p>
      <p className="sandbox-policy-detail">
        Direct mode on enrolled machines:{' '}
        {floor.direct_on_machines ? 'allowed (an agent may run as its user, with no sandbox)' : 'off (every agent on a machine runs in its sandbox)'}
      </p>
    </div>
  );
}

function PendingRequest({
  request,
  canWiden,
  busy,
  onAnswer,
}: {
  request: AccessRequestRecord;
  canWiden: boolean;
  busy: string | null;
  onAnswer: (request: AccessRequestRecord, decision: 'approve' | 'reject', scope?: AccessScope) => void;
}) {
  const sending = busy?.startsWith(`${request.id}:`) ? busy.slice(request.id.length + 1) : null;
  return (
    <li className="sandbox-policy-request" data-request-id={request.id}>
      <div className="sandbox-policy-request-head">
        <span className="sandbox-policy-list-host">{hostPortLabel(request.host, request.port)}</span>
        <Badge variant="outline">{proposedRuleLabel(request.rule)}</Badge>
        <span className="sandbox-policy-detail">{when(request.created_at)}</span>
      </div>
      <p className="sandbox-policy-detail">
        Process: <code>{request.binary || 'not named'}</code>
      </p>
      <div className="sandbox-policy-actions">
        <Button size="sm" disabled={busy !== null} onClick={() => onAnswer(request, 'approve', 'sandbox')}>
          {sending === 'sandbox' && <Spinner size={12} />}
          Allow in this sandbox
        </Button>
        {canWiden && (
          <Button
            size="sm"
            variant="secondary"
            disabled={busy !== null}
            onClick={() => onAnswer(request, 'approve', 'workspace')}
          >
            {sending === 'workspace' && <Spinner size={12} />}
            Allow in this workspace
          </Button>
        )}
        <Button size="sm" variant="destructive-ghost" disabled={busy !== null} onClick={() => onAnswer(request, 'reject')}>
          {sending === 'reject' && <Spinner size={12} />}
          Reject
        </Button>
      </div>
    </li>
  );
}

export function WorkspaceSandboxPolicy({
  workspaceId,
  organizationId,
  api,
}: {
  workspaceId: string;
  organizationId: string | null;
  api: SandboxPolicyApi;
}) {
  const currentUserId = useAuthStore((s) => s.user?.id ?? null);
  const [status, setStatus] = useState<Status>('loading');
  const [read, setRead] = useState<PolicyRead | null>(null);
  const [draft, setDraft] = useState<PolicyDraft | null>(null);
  const [effective, setEffective] = useState<EffectivePolicy | null>(null);
  const [floor, setFloor] = useState<SandboxPolicy | null>(null);
  const [pending, setPending] = useState<AccessRequestRecord[]>([]);
  const [pendingCursor, setPendingCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [recent, setRecent] = useState<AccessRequestRecord[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const loadRequests = useCallback(
    async (signal?: AbortSignal) => {
      const [open, ...decided] = await Promise.all([
        api.accessRequests(workspaceId, { state: 'pending', limit: PENDING_PAGE }, signal),
        ...DECIDED.map((state) => api.accessRequests(workspaceId, { state, limit: RECENT }, signal)),
      ]);
      setPending(open.items);
      setPendingCursor(open.cursor);
      setRecent(
        decided
          .flatMap((page) => page.items)
          .sort((a, b) => decidedAt(b).localeCompare(decidedAt(a)))
          .slice(0, RECENT),
      );
    },
    [api, workspaceId],
  );

  const loadEffective = useCallback(
    async (signal?: AbortSignal) => setEffective(await api.effective(workspaceId, signal)),
    [api, workspaceId],
  );

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const answer = await api.workspace(workspaceId, signal);
        setRead(answer);
        setDraft(draftOf(answer.policy));
        setStatus('ready');
        await Promise.all([
          loadEffective(signal).catch(() => setEffective(null)),
          organizationId
            ? api
                .organization(organizationId, signal)
                .then((org) => setFloor(org.policy))
                .catch(() => setFloor(null))
            : Promise.resolve(),
          answer.rights.approve ? loadRequests(signal).catch(() => undefined) : Promise.resolve(),
        ]);
      } catch (err) {
        if (signal?.aborted) return;
        if (isApiError(err, 'not_found')) setStatus('not_offered');
        else if (isApiError(err, 'forbidden')) setStatus('forbidden');
        else setStatus('error');
      }
    },
    [api, workspaceId, organizationId, loadEffective, loadRequests],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const loadMorePending = async () => {
    if (!pendingCursor) return;
    setLoadingMore(true);
    try {
      const next = await api.accessRequests(workspaceId, { state: 'pending', cursor: pendingCursor, limit: PENDING_PAGE });
      setPending((shown) => [...shown, ...next.items.filter((r) => !shown.some((s) => s.id === r.id))]);
      setPendingCursor(next.cursor);
    } catch (err) {
      toast({ tone: 'error', title: 'More requests could not be read', detail: isApiError(err) ? err.message : undefined });
    } finally {
      setLoadingMore(false);
    }
  };

  const changed = useMemo(() => !!read && !!draft && draftChanged(draft, read.policy), [read, draft]);
  const editable = read?.rights.update === true;
  const approver = read?.rights.approve === true;

  const save = async () => {
    if (!read || !draft) return;
    setSaving(true);
    setError(null);
    try {
      const saved = await api.saveWorkspace(workspaceId, {
        allowed: draft.allowed,
        blocked: draft.blocked,
        if_version: read.policy.version,
      });
      setRead({ policy: saved.policy, rights: read.rights });
      setDraft(draftOf(saved.policy));
      toast({ tone: 'success', title: savedSummary(saved.sandboxes) });
      await loadEffective().catch(() => undefined);
    } catch (err) {
      setError(saveErrorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const answer = async (request: AccessRequestRecord, decision: 'approve' | 'reject', scope?: AccessScope) => {
    setBusy(`${request.id}:${decision === 'reject' ? 'reject' : scope}`);
    try {
      let answered: AccessRequestRecord;
      try {
        answered = await api.answer(workspaceId, request.id, {
          session_id: request.session_id,
          decision,
          scope: scope ?? 'sandbox',
        });
      } catch (err) {
        if (isApiError(err, 'conflict')) toast({ tone: 'info', title: 'This request is not open any more' });
        else toast({ tone: 'error', title: 'The answer was not sent', detail: isApiError(err) ? err.message : undefined });
        return;
      }
      toast({ tone: 'success', title: `${hostPortLabel(answered.host, answered.port)}: ${decisionLabel(answered)}` });
      if (decision === 'approve' && scope === 'workspace') {
        // The host is in the workspace's allowed list now, at a new version. Unsaved edits stay:
        // the new host joins them, and the next save sends the new version. The answer is sent
        // already: a failed read says so, and never asks for the answer again.
        try {
          const fresh = await api.workspace(workspaceId);
          const before = read;
          setRead(fresh);
          setDraft((now) =>
            now && before && draftChanged(now, before.policy)
              ? draftWithNewEntries(now, before.policy, fresh.policy)
              : draftOf(fresh.policy),
          );
        } catch {
          toast({
            tone: 'error',
            title: 'The host is allowed, but the policy was not read again',
            detail: 'Reload the page before you save: a save now would be refused.',
          });
        }
        await loadEffective().catch(() => undefined);
      }
    } finally {
      setBusy(null);
      await loadRequests().catch(() => undefined);
    }
  };

  const header = (
    <SettingsPageHeader
      title="Sandbox policy"
      description="The hosts that the agents' sandboxes in this workspace may reach. The organization's blocks win over every entry here."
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
            title="Agent sessions are not offered in this workspace"
          />
        ) : (
          <Notice tone="error">
            {status === 'forbidden' ? 'You may not read the sandbox policy of this workspace.' : 'The sandbox policy could not be read.'}
          </Notice>
        )}
      </div>
    );
  }

  const inactive = effective?.inactive ?? [];

  return (
    <div className="sandbox-policy-page" data-testid="workspace-sandbox-policy">
      {header}
      {!editable && <Notice>You can read this policy. Only the workspace's admins change it.</Notice>}
      {error && <Notice tone="error">{error}</Notice>}

      {approver && (
        <Card
          title="Pending access requests"
          description="An agent's sandbox denied these connections. Allow the host in that sandbox only, or in every sandbox of this workspace."
          flush
        >
          {pending.length === 0 ? (
            <p className="sandbox-policy-list-empty p-4">No request waits for an answer.</p>
          ) : (
            <>
              <ul data-testid="sandbox-policy-pending">
                {pending.map((request) => (
                  <PendingRequest
                    key={request.id}
                    request={request}
                    canWiden={editable}
                    busy={busy}
                    onAnswer={(r, decision, scope) => void answer(r, decision, scope)}
                  />
                ))}
              </ul>
              {pendingCursor && (
                <div className="sandbox-policy-more">
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={loadingMore}
                    onClick={() => void loadMorePending()}
                    data-testid="sandbox-policy-pending-more"
                  >
                    {loadingMore && <Spinner size={12} />}
                    Show more
                  </Button>
                </div>
              )}
            </>
          )}
        </Card>
      )}

      <Card title="Allowed hosts" description="Every sandbox of this workspace reaches them, unless a level blocks them.">
        <AllowedListEditor
          testId="sandbox-policy-allowed"
          entries={draft.allowed}
          onChange={(allowed) => setDraft({ ...draft, allowed })}
          readOnly={!editable}
          emptyText="No host is allowed in this workspace."
        />
      </Card>

      <Card title="Blocked hosts" description="No sandbox of this workspace reaches them.">
        <PatternListEditor
          testId="sandbox-policy-blocked"
          entries={draft.blocked}
          onChange={(blocked) => setDraft({ ...draft, blocked })}
          readOnly={!editable}
          emptyText="No host is blocked in this workspace."
          addLabel="Block a host"
        />
      </Card>

      <Card title="Inactive entries" description="Allowed entries that a block or the organization's boundary leaves out, and why.">
        {inactive.length === 0 ? (
          <p className="sandbox-policy-list-empty">No entry is inactive.</p>
        ) : (
          <ul className="sandbox-policy-list-rows" data-testid="sandbox-policy-inactive">
            {inactive.map((item) => (
              <li key={`${item.rule.name}-${item.reason}`} className="sandbox-policy-list-row" data-host={item.rule.host}>
                <span className="sandbox-policy-allowed">
                  <span className="sandbox-policy-list-host">{hostPortLabel(item.rule.host, item.rule.port)}</span>
                  <Badge variant="outline">{sourceLabel(item.rule.source)}</Badge>
                  <Badge variant="warning">{inactiveReasonLabel(item.reason)}</Badge>
                  <span className="sandbox-policy-detail">{item.detail}</span>
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card title="The organization's rules" description="They apply to every sandbox of this workspace. Read only.">
        <OrganizationRules floor={floor} effective={effective} />
      </Card>

      {approver && (
        <Card title="Recent decisions" flush>
          {recent.length === 0 ? (
            <p className="sandbox-policy-list-empty p-4">No request was answered yet.</p>
          ) : (
            <ul data-testid="sandbox-policy-recent">
              {recent.map((request) => {
                const who = request.state === 'refused' ? '' : answeredBy(request.decided_by, currentUserId);
                return (
                  <li key={request.id} className="sandbox-policy-request" data-request-id={request.id}>
                    <div className="sandbox-policy-request-head">
                      <span className="sandbox-policy-list-host">{hostPortLabel(request.host, request.port)}</span>
                      <Badge variant={request.state === 'approved' ? 'success' : 'neutral'}>{decisionLabel(request)}</Badge>
                      <span className="sandbox-policy-detail">
                        {[who, when(request.decided_at ?? request.updated_at)].filter(Boolean).join(' · ')}
                      </span>
                    </div>
                    {request.reason && <p className="sandbox-policy-detail">{request.reason}</p>}
                  </li>
                );
              })}
            </ul>
          )}
        </Card>
      )}
    </div>
  );
}

export default function WorkspaceSandboxPolicyPage() {
  const workspaceId = useParams().workspaceId as string;
  const organizationId = useWorkspaceStore(
    (s) => s.workspaces.find((w) => w.id === workspaceId)?.organizationId ?? null,
  );
  const api = useMemo(() => createSandboxPolicyApi(authFetch), []);
  return (
    <WorkspaceSandboxPolicy key={workspaceId} workspaceId={workspaceId} organizationId={organizationId} api={api} />
  );
}
