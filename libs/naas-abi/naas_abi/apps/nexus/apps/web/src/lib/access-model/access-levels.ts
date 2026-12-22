/**
 * Access levels (`GET|PUT /api/workspaces/{id}/access-levels?kind=&policy=`): how far people go
 * with each Nexus feature (`kind=feature`, its `nexus:` actions) or core service (`kind=service`,
 * an engine service's actions: the triple store's graphs, object storage...). In "<W> access" a
 * level is a cap for everyone in the workspace (`mode: 'cap'`, Denies above it); in another policy
 * what it grants its holders (`mode: 'grant'`, Allows up to it).
 */
import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { msg, UserError, type Message } from '@/i18n/message';
import { authFetch } from '@/stores/auth';
import { targetApiPath } from './target';

type Fetcher = (url: string, options?: RequestInit) => Promise<Response>;

export type AccessLevel = 'none' | 'read' | 'write' | 'admin';
export type LevelKind = 'feature' | 'service';

/** A level's name as a message; a component can show it with `useText` or `useLevelLabel`. */
export const LEVEL_LABELS: Record<AccessLevel, Message> = {
  none: msg('access.levels.label.none'),
  read: msg('access.levels.label.read'),
  write: msg('access.levels.label.write'),
  admin: msg('access.levels.label.admin'),
};

export type LevelRow = {
  /** `feature:<key>` or `service:<service>`. */
  key: string;
  kind: LevelKind;
  /** The feature key or the service name. */
  name: string;
  label: string;
  level: AccessLevel;
  /** The levels it may take, lowest first. */
  choices: AccessLevel[];
  /** Its actions by the level that brings them (`read`: list and read). */
  actions: Partial<Record<'read' | 'write' | 'admin', string[]>>;
  /** The highest level the policies above allow it (the organization's cap for a workspace);
   *  null or absent: nothing above caps it. */
  ceiling?: AccessLevel | null;
};

const LEVEL_ORDER: AccessLevel[] = ['none', 'read', 'write', 'admin'];

/** The row with the levels the ceiling allows alone (its current level kept, to be seen and
 *  lowered): a workspace offers no level its organization caps (#1690). */
export function withinCeiling(row: LevelRow): LevelRow {
  if (!row.ceiling) return row;
  const top = LEVEL_ORDER.indexOf(row.ceiling);
  return {
    ...row,
    choices: row.choices.filter((level) => LEVEL_ORDER.indexOf(level) <= top || level === row.level),
  };
}

type PolicyRef = { id: string; name: string; owner_scope: string };

export type LevelsState = {
  workspace_id: string;
  kind: LevelKind;
  /** `cap` in "<W> access" (everyone, admins included), `grant` in another policy. */
  mode: 'cap' | 'grant';
  access_policy: PolicyRef | null;
  policy: PolicyRef | null;
  policies: PolicyRef[];
  editable: boolean;
  reason: string | null;
  /** False for an access policy in an older form: it narrows nothing, its levels are not set
   *  here (`editable` false). Absent: an allow-list (`isAllowList`). */
  allow_list?: boolean;
  rows: LevelRow[];
};

export class AccessLevelsError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'AccessLevelsError';
    this.status = status;
  }
}

/** A refusal with no words of its own: a message of the catalog (a `UserError`), with its status. */
class AccessLevelsRefusal extends UserError {
  readonly status: number;

  constructor(text: Message, status: number) {
    super(text);
    this.status = status;
  }
}

async function failure(response: Response, fallback: Message): Promise<AccessLevelsError | AccessLevelsRefusal> {
  let detail = '';
  try {
    const raw = (await response.json())?.detail;
    if (typeof raw === 'string') detail = raw;
    else if (Array.isArray(raw) && raw[0]?.msg) detail = String(raw[0].msg);
  } catch {
    // no JSON body
  }
  return detail ? new AccessLevelsError(detail, response.status) : new AccessLevelsRefusal(fallback, response.status);
}

/** A level's name in the page's language (`access.levels.label`). */
export function useLevelLabel(): (level: AccessLevel) => string {
  const t = useTranslations('access.levels.label');
  return useMemo(() => (level: AccessLevel) => t(level), [t]);
}

/** The hint of a level, as the policy edited reads it: a message to show with `useText`. */
export function levelHint(level: AccessLevel, mode: 'cap' | 'grant'): Message {
  if (mode === 'cap') {
    if (level === 'none') return msg('access.levels.hint.cap.none');
    if (level === 'admin') return msg('access.levels.hint.cap.admin');
    return msg('access.levels.hint.cap.other', { level });
  }
  return level === 'none' ? msg('access.levels.hint.grant.none') : msg('access.levels.hint.grant.other', { level });
}

export function createAccessLevelsApi(fetcher: Fetcher = authFetch) {
  const path = (workspaceId: string, kind: LevelKind, policyId?: string | null) =>
    `${targetApiPath(workspaceId)}/access-levels?kind=${kind}${
      policyId ? `&policy=${encodeURIComponent(policyId)}` : ''
    }`;
  return {
    read: async (workspaceId: string, kind: LevelKind, policyId?: string | null): Promise<LevelsState> => {
      const response = await fetcher(path(workspaceId, kind, policyId));
      if (!response.ok) throw await failure(response, msg('access.levels.apiErrors.read', { status: response.status }));
      return (await response.json()) as LevelsState;
    },
    /** One write of the policy edited: every change or none (403, 422 name why). */
    save: async (
      workspaceId: string,
      kind: LevelKind,
      changes: Record<string, AccessLevel>,
      policyId?: string | null,
    ): Promise<LevelsState> => {
      const response = await fetcher(path(workspaceId, kind, policyId), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ changes }),
      });
      if (!response.ok) throw await failure(response, msg('access.levels.apiErrors.save', { status: response.status }));
      return (await response.json()) as LevelsState;
    },
  };
}

export type AccessLevelsApi = ReturnType<typeof createAccessLevelsApi>;
