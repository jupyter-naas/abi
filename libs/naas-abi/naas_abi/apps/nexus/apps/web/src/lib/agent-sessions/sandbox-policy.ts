/**
 * The sandbox policies and the access requests of the agents' sandboxes
 * (`/api/agent-sessions/sandbox-policy/...`, `/api/agent-sessions/access-requests`):
 * typed calls, and the pure helpers of the pages and the session's card.
 *
 * An organisation's policy is the floor: blocked hosts, the boundary (`may_allow`: when it
 * is not empty, a workspace allows only hosts inside it), allowed hosts and the switch of
 * the access requests. A workspace's policy holds allowed and blocked hosts. A block at
 * any level wins. Every route is a 404 when the feature `agent_session` is not offered.
 */
import { msg, translate } from '@/i18n/message';
import { AGENT_SESSIONS_API, errorFromBody, isApiError, type FetchFn } from './api';

export type Protocol = 'rest' | 'tcp';
export type Access = 'read-only' | 'read-write' | 'full';

export interface AllowedEntry {
  host: string;
  port: number;
  /** Absolute paths (a glob such as `/usr/bin/*` too); none: the platform's default list. */
  binaries: string[];
  protocol: Protocol;
  access: Access;
  note: string;
}

/** A blocked or a boundary entry: a host pattern, and a port (null: every port). */
export interface HostPatternEntry {
  host: string;
  port: number | null;
}

export interface SandboxPolicy {
  container: string;
  level: 'organization' | 'workspace' | 'project';
  allowed: AllowedEntry[];
  blocked: HostPatternEntry[];
  may_allow: HostPatternEntry[];
  access_requests: boolean;
  /** The organization's only: an agent may run directly as its user, with no sandbox, on the
   *  user's own enrolled machine (the machine's node and the session must ask for it too). */
  direct_on_machines: boolean;
  /** The version read (0: none stored yet): a save sends it back. */
  version: number;
  updated_by: string | null;
  updated_at: string | null;
}

export interface PolicyRights {
  /** The caller may change this policy (`UpdateSandboxPolicy`). */
  update: boolean;
  /** The caller may answer the access requests here (`ApproveAccess`). */
  approve: boolean;
}

export interface PolicyRead {
  policy: SandboxPolicy;
  rights: PolicyRights;
}

export interface PolicySaved {
  policy: SandboxPolicy;
  sandboxes: { updated: number; failed: number; pending: number };
}

export interface PolicyRule {
  name: string;
  host: string;
  port: number;
  binaries: string[];
  protocol: Protocol;
  access: Access;
  /** `platform`, `abi`, `grant`, or the level of its document: `organization`, `workspace`, `project`. */
  source: string;
  note: string;
}

export interface InactiveRule {
  rule: PolicyRule;
  reason: 'blocked' | 'outside_boundary' | 'host' | string;
  detail: string;
}

export interface EffectivePolicy {
  container: string;
  hash: string;
  rules: PolicyRule[];
  inactive: InactiveRule[];
}

export type AccessRequestState = 'pending' | 'approved' | 'rejected' | 'refused' | 'closed';

export interface ProposedRule {
  name?: string;
  host?: string;
  port?: number;
  protocol?: string;
  access?: string;
  binaries?: string[];
}

export interface AccessRequestRecord {
  id: string;
  session_id: string;
  sandbox_id: string;
  container: string;
  organization: string | null;
  workspace: string | null;
  project: string | null;
  host: string;
  port: number;
  binary: string;
  protocol: string;
  access: string;
  rule: ProposedRule;
  state: AccessRequestState | string;
  reason: string | null;
  decided_by: string | null;
  scope: 'sandbox' | 'workspace' | 'project' | null;
  owner: string;
  created_at: string | null;
  updated_at: string | null;
  decided_at: string | null;
}

export interface AccessRequestPage {
  items: AccessRequestRecord[];
  cursor: string | null;
}

export type AccessScope = 'sandbox' | 'workspace';

export interface AccessAnswerInput {
  session_id: string;
  decision: 'approve' | 'reject';
  scope?: AccessScope;
}

/** What the caller may answer of a session's access requests: approve (in the sandbox; in
 *  the workspace too with `allow_in_workspace`), and reject (the session's owner, or an
 *  approver). */
export interface SessionAccessRights {
  approve: boolean;
  allow_in_workspace: boolean;
  reject: boolean;
}

export interface WorkspacePolicyInput {
  allowed: AllowedEntry[];
  blocked: HostPatternEntry[];
  if_version: number;
}

export interface OrganizationPolicyInput extends WorkspacePolicyInput {
  may_allow: HostPatternEntry[];
  access_requests: boolean;
  /** Off unless sent: a save without it turns direct mode off. */
  direct_on_machines: boolean;
}

const POLICY_API = `${AGENT_SESSIONS_API}/sandbox-policy`;
const id = (value: string) => encodeURIComponent(value);

export function createSandboxPolicyApi(fetchFn: FetchFn) {
  async function call<T>(url: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    if (init.body !== undefined) headers.set('Content-Type', 'application/json');
    const res = await fetchFn(url, { ...init, headers });
    if (!res.ok) {
      const body = await res.json().catch(() => null);
      throw errorFromBody(res.status, body);
    }
    return (await res.json()) as T;
  }
  const send = <T>(method: string, url: string, body: unknown) =>
    call<T>(url, { method, body: JSON.stringify(body) });

  return {
    organization: (orgId: string, signal?: AbortSignal) =>
      call<PolicyRead>(`${POLICY_API}/organizations/${id(orgId)}`, { signal }),
    saveOrganization: (orgId: string, input: OrganizationPolicyInput) =>
      send<PolicySaved>('PUT', `${POLICY_API}/organizations/${id(orgId)}`, input),
    workspace: (workspaceId: string, signal?: AbortSignal) =>
      call<PolicyRead>(`${POLICY_API}/workspaces/${id(workspaceId)}`, { signal }),
    saveWorkspace: (workspaceId: string, input: WorkspacePolicyInput) =>
      send<PolicySaved>('PUT', `${POLICY_API}/workspaces/${id(workspaceId)}`, input),
    effective: (workspaceId: string, signal?: AbortSignal) =>
      call<EffectivePolicy>(`${POLICY_API}/workspaces/${id(workspaceId)}/effective`, { signal }),
    accessRequests: (
      workspaceId: string,
      params: { state?: AccessRequestState; cursor?: string | null; limit?: number } = {},
      signal?: AbortSignal,
    ) => {
      const search = new URLSearchParams({ workspace_id: workspaceId });
      if (params.state) search.set('state', params.state);
      if (params.cursor) search.set('cursor', params.cursor);
      if (params.limit) search.set('limit', String(params.limit));
      return call<AccessRequestPage>(`${AGENT_SESSIONS_API}/access-requests?${search.toString()}`, { signal });
    },
    answer: (workspaceId: string, requestId: string, input: AccessAnswerInput) =>
      send<AccessRequestRecord>(
        'POST',
        `${AGENT_SESSIONS_API}/access-requests/${id(requestId)}/answer?workspace_id=${id(workspaceId)}`,
        input,
      ),
    sessionRights: (sessionId: string, signal?: AbortSignal) =>
      call<SessionAccessRights>(`${AGENT_SESSIONS_API}/${id(sessionId)}/access-rights`, { signal }),
  };
}

export type SandboxPolicyApi = ReturnType<typeof createSandboxPolicyApi>;

// -- the lists, in words -----------------------------------------------------------------

export const DEFAULT_PORT = 443;

/** `api.example.com:443`; a pattern with no port: `*.example.com (every port)`. */
export function patternLabel(entry: HostPatternEntry): string {
  return entry.port === null ? translate(msg('settings.sandboxPolicy.everyPort', { host: entry.host })) : `${entry.host}:${entry.port}`;
}

export function hostPortLabel(host: string, port: number): string {
  return `${host}:${port}`;
}

/**
 * A host and an optional port as a person types them (`api.example.com`, `*.example.com`,
 * `pypi.org:443`), or an error in words. The service checks the host itself: here only the
 * shape, so the message comes before a save.
 */
export function parseHostPort(text: string): { host: string; port: number | null } | { error: string } {
  const value = text.trim().toLowerCase();
  if (!value) return { error: translate(msg('settings.sandboxPolicy.errors.host')) };
  if (/\s|\/|@/.test(value)) return { error: translate(msg('settings.sandboxPolicy.errors.hostOnly')) };
  const at = value.lastIndexOf(':');
  if (at < 0) return { host: value, port: null };
  const host = value.slice(0, at);
  const portText = value.slice(at + 1);
  const port = Number(portText);
  if (!host) return { error: translate(msg('settings.sandboxPolicy.errors.hostBeforePort')) };
  if (!/^\d+$/.test(portText) || port < 1 || port > 65535) return { error: translate(msg('settings.sandboxPolicy.errors.port')) };
  return { host, port };
}

/** The binaries of an allowed entry as a person types them: absolute paths, separated by commas. */
export function parseBinaries(text: string): string[] | { error: string } {
  const paths = text
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean);
  const bad = paths.find((path) => !path.startsWith('/'));
  if (bad) return { error: translate(msg('settings.sandboxPolicy.errors.binary', { path: bad })) };
  return paths;
}

export function sameHostPort(a: { host: string; port: number | null }, b: { host: string; port: number | null }): boolean {
  return a.host === b.host && a.port === b.port;
}

/** Where a composed rule comes from, in words. */
export function sourceLabel(source: string): string {
  switch (source) {
    case 'organization':
      return translate(msg('common.organization'));
    case 'workspace':
      return translate(msg('common.thisWorkspace'));
    case 'project':
      return translate(msg('settings.sandboxPolicy.sources.project'));
    case 'grant':
      return translate(msg('settings.sandboxPolicy.sources.grant'));
    case 'abi':
      return 'ABI';
    case 'platform':
      return translate(msg('common.platform'));
    default:
      return source;
  }
}

/** Why an entry is inactive, in words. */
export function inactiveReasonLabel(reason: string): string {
  if (reason === 'blocked') return translate(msg('settings.sandboxPolicy.reasons.blocked'));
  if (reason === 'outside_boundary') return translate(msg('settings.sandboxPolicy.reasons.outsideBoundary'));
  if (reason === 'host') return translate(msg('settings.sandboxPolicy.reasons.sandboxHost'));
  return reason;
}

/** The answer of a save, in words: how many running sandboxes got the new policy. */
export function savedSummary(sandboxes: PolicySaved['sandboxes']): string {
  const { updated, failed, pending } = sandboxes;
  const parts: string[] = [];
  if (updated) parts.push(translate(msg('settings.sandboxPolicy.saved.updated', { count: updated })));
  if (pending) parts.push(translate(msg('settings.sandboxPolicy.saved.pending', { count: pending })));
  if (failed) parts.push(translate(msg('settings.sandboxPolicy.saved.failed', { count: failed })));
  return parts.length ? translate(msg('settings.sandboxPolicy.saved.summary', { parts: parts.join(', ') })) : translate(msg('common.savedDot'));
}

/** An answered request, in words: "Allowed in this sandbox", "Rejected", ... */
export function decisionLabel(record: Pick<AccessRequestRecord, 'state' | 'scope'>): string {
  switch (record.state) {
    case 'approved':
      if (record.scope === 'workspace') return translate(msg('settings.sandboxPolicy.decisions.workspace'));
      if (record.scope === 'project') return translate(msg('settings.sandboxPolicy.decisions.project'));
      return translate(msg('settings.sandboxPolicy.decisions.sandbox'));
    case 'rejected':
      return translate(msg('settings.sandboxPolicy.decisions.rejected'));
    case 'refused':
      return translate(msg('settings.sandboxPolicy.decisions.refused'));
    case 'closed':
      return translate(msg('settings.sandboxPolicy.decisions.closed'));
    case 'pending':
      return translate(msg('settings.sandboxPolicy.decisions.waits'));
    default:
      return record.state;
  }
}

/** The process and the rule a request proposes, in words. */
export function proposedRuleLabel(rule: ProposedRule): string {
  const parts = [rule.protocol === 'tcp' ? 'TCP' : 'HTTP'];
  if (rule.access) parts.push(rule.access);
  return parts.join(', ');
}

// -- a page's draft ------------------------------------------------------------------------

/** What a page edits of a policy, before a save. */
export interface PolicyDraft {
  allowed: AllowedEntry[];
  blocked: HostPatternEntry[];
  may_allow: HostPatternEntry[];
  access_requests: boolean;
  direct_on_machines: boolean;
}

export function draftOf(policy: SandboxPolicy): PolicyDraft {
  return {
    allowed: policy.allowed,
    blocked: policy.blocked,
    may_allow: policy.may_allow,
    access_requests: policy.access_requests,
    // An API without the field: off.
    direct_on_machines: policy.direct_on_machines === true,
  };
}

/** Whether the draft differs from the policy as read. */
export function draftChanged(draft: PolicyDraft, policy: SandboxPolicy): boolean {
  return JSON.stringify(draft) !== JSON.stringify(draftOf(policy));
}

/** Whether two allowed entries are the same entry: each field, the binaries in any order. Two
 *  entries for one host and port can differ (an approval adds one for each process that asked). */
export function sameAllowedEntry(a: AllowedEntry, b: AllowedEntry): boolean {
  const binaries = (entry: AllowedEntry) => JSON.stringify([...entry.binaries].sort());
  return (
    sameHostPort(a, b) &&
    a.protocol === b.protocol &&
    a.access === b.access &&
    a.note === b.note &&
    binaries(a) === binaries(b)
  );
}

/** The draft after the workspace's list changed under it (an approval in the workspace): the
 *  entries the new policy adds go in the draft too, and the person's other edits stay. */
export function draftWithNewEntries(draft: PolicyDraft, before: SandboxPolicy, after: SandboxPolicy): PolicyDraft {
  const added = after.allowed.filter((entry) => !before.allowed.some((old) => sameAllowedEntry(old, entry)));
  const missing = added.filter((entry) => !draft.allowed.some((mine) => sameAllowedEntry(mine, entry)));
  return missing.length ? { ...draft, allowed: [...draft.allowed, ...missing] } : draft;
}

/** A refused save, in words: a conflict asks for a reload; the service's message otherwise. */
export function saveErrorMessage(error: unknown): string {
  if (isApiError(error, 'conflict')) {
    return translate(msg('settings.sandboxPolicy.errors.conflict'));
  }
  if (isApiError(error, 'forbidden')) return translate(msg('settings.sandboxPolicy.errors.forbidden'));
  if (isApiError(error, 'not_found')) return translate(msg('settings.sandboxPolicy.errors.notOffered'));
  if (isApiError(error)) return error.message;
  return translate(msg('settings.sandboxPolicy.errors.notSaved'));
}
