/**
 * Own logins: the person's own credentials for an agent kind (a Claude
 * subscription token made with `claude setup-token`), through /api/agent-logins
 * (see services/agent_logins in the API).
 *
 * A token goes to the API once, in the body of an add or a replace, and is
 * never kept here, never logged and never shown again: no answer has it.
 *
 * Every route is a 404 when the platform does not offer the feature
 * `agent_session_logins`: the probe (`probeLogins`) reads that as "off".
 */
import { formatter } from '@/i18n/format';
import { msg, translate, TextError, type Message, type Text } from '@/i18n/message';
import { authFetch } from '@/stores/auth';

export const CLAUDE_CODE_TOKEN = 'claude_code_token';
/** The order entry for the organisation's key, after or between own logins. */
export const ORGANISATION = 'organisation';
export const MAX_TOKEN = 4096;
/** The code of a list that is a 404: the platform does not offer own logins. */
export const LOGINS_NOT_OFFERED = 'LOGINS_NOT_OFFERED';
export const NOT_OFFERED_MESSAGE =
  msg('account.logins.notOffered');
export const MAX_LOGIN_NAME = 100;

export type LoginState = 'ok' | 'out' | 'rejected' | 'unreadable';

export type UsageWindow = {
  /** `five_hour`, `seven_day`, `seven_day_opus`, `seven_day_sonnet`. */
  name: string;
  /** Percent: 100 or more is the limit. */
  utilization: number;
  resets_at: string | null;
};

export type UsageReading = {
  read_at: string;
  windows: UsageWindow[];
  extra_usage: boolean | null;
};

export type Login = {
  id: string;
  kind: string;
  kind_label: string;
  name: string;
  state: LoginState;
  created_at: string;
  updated_at: string;
  token_set_at: string;
  acknowledgement_version: number;
  out_until: string | null;
  usage: UsageReading | null;
  /** False when the token cannot read its usage (no `user:profile` scope). */
  usage_available: boolean;
  usage_checked_at: string | null;
};

export type Acknowledgement = { version: number; text: string };

export type LoginList = {
  logins: Login[];
  /** kind -> login ids, and `organisation` at most once. */
  orders: Record<string, string[]>;
  /** kind -> its label. */
  kinds: Record<string, string>;
  acknowledgement: Acknowledgement;
};

export type LoginOrder = { kind: string; entries: string[] };

type Fetcher = (url: string, options?: RequestInit) => Promise<Response>;

const BASE = '/api/agent-logins';

/** What the API said went wrong, in words for the user. Never a token. */
export class LoginsError extends TextError {
  readonly status: number;
  readonly code: string | null;

  constructor(text: Text, status: number, code: string | null = null) {
    super(text);
    this.name = 'LoginsError';
    this.status = status;
    this.code = code;
  }
}

async function failure(response: Response, fallback: Message): Promise<LoginsError> {
  let detail = '';
  let code: string | null = null;
  try {
    const body = await response.json();
    if (typeof body?.detail === 'string') detail = body.detail;
    else if (typeof body?.detail?.message === 'string') {
      detail = body.detail.message;
      code = typeof body.detail.code === 'string' ? body.detail.code : null;
    }
  } catch {
    // no JSON body
  }
  if (response.status === 404) {
    return new LoginsError(
      detail === 'Not found' ? msg('account.logins.errors.gone') : fallback,
      404,
      code,
    );
  }
  if (response.status === 422 && code === null) {
    // A body the API refused: its own words name fields, never values.
    return new LoginsError(fallback, 422, null);
  }
  return new LoginsError(detail || fallback, response.status, code);
}

function json(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

export type LoginsProbe = 'on' | 'off' | 'error';

/** Whether the platform offers own logins: the list answers (on), or is a 404 (off). */
export async function probeLogins(fetcher: Fetcher = authFetch): Promise<LoginsProbe> {
  try {
    const response = await fetcher(BASE);
    if (response.ok) return 'on';
    return response.status === 404 ? 'off' : 'error';
  } catch {
    return 'error';
  }
}

/** The signed-in user's logins; with `refresh`, each one's usage read again first. */
export async function listLogins(
  { refresh = false }: { refresh?: boolean } = {},
  fetcher: Fetcher = authFetch,
): Promise<LoginList> {
  const response = await fetcher(refresh ? `${BASE}?refresh=true` : BASE);
  // The list is never "a login that is gone": its 404 says the feature is off.
  if (response.status === 404) throw new LoginsError(NOT_OFFERED_MESSAGE, 404, LOGINS_NOT_OFFERED);
  if (!response.ok) throw await failure(response, msg('account.logins.errors.load'));
  return (await response.json()) as LoginList;
}

/**
 * A pasted token without the spaces and line breaks at its edges: a copy often
 * adds one. Inside, the API refuses any space or line break.
 */
export function cleanToken(token: string): string {
  return token.trim();
}

export async function addLogin(
  input: { kind: string; name: string; token: string; acknowledged: number },
  fetcher: Fetcher = authFetch,
): Promise<Login> {
  const response = await fetcher(
    BASE,
    json('POST', {
      kind: input.kind,
      name: input.name.trim(),
      token: cleanToken(input.token),
      acknowledged: input.acknowledged,
    }),
  );
  if (!response.ok) throw await failure(response, msg('account.logins.errors.add'));
  return (await response.json()) as Login;
}

export async function renameLogin(id: string, name: string, fetcher: Fetcher = authFetch): Promise<Login> {
  const response = await fetcher(`${BASE}/${encodeURIComponent(id)}`, json('PATCH', { name: name.trim() }));
  if (!response.ok) throw await failure(response, msg('account.logins.errors.rename'));
  return (await response.json()) as Login;
}

export async function replaceToken(id: string, token: string, fetcher: Fetcher = authFetch): Promise<Login> {
  const response = await fetcher(
    `${BASE}/${encodeURIComponent(id)}`,
    json('PATCH', { token: cleanToken(token) }),
  );
  if (!response.ok) throw await failure(response, msg('account.logins.errors.replace'));
  return (await response.json()) as Login;
}

export async function removeLogin(id: string, fetcher: Fetcher = authFetch): Promise<void> {
  const response = await fetcher(`${BASE}/${encodeURIComponent(id)}`, { method: 'DELETE' });
  if (!response.ok) throw await failure(response, msg('account.logins.errors.remove'));
}

export async function setLoginOrder(
  kind: string,
  entries: string[],
  fetcher: Fetcher = authFetch,
): Promise<LoginOrder> {
  const response = await fetcher(`${BASE}/order`, json('PUT', { kind, entries }));
  if (!response.ok) throw await failure(response, msg('account.logins.errors.order'));
  return (await response.json()) as LoginOrder;
}

export async function refreshLoginUsage(id: string, fetcher: Fetcher = authFetch): Promise<Login> {
  const response = await fetcher(`${BASE}/${encodeURIComponent(id)}/usage`, { method: 'POST' });
  if (!response.ok) throw await failure(response, msg('account.logins.errors.usage'));
  return (await response.json()) as Login;
}

// -- the order --------------------------------------------------------------------

/** `entries` with the one at `index` moved up (-1) or down (+1); unchanged at an edge. */
export function moveEntry(entries: string[], index: number, by: -1 | 1): string[] {
  const to = index + by;
  if (index < 0 || index >= entries.length || to < 0 || to >= entries.length) return entries;
  const moved = [...entries];
  [moved[index], moved[to]] = [moved[to], moved[index]];
  return moved;
}

/** `entries` with the organisation's key added at the end, or taken out. */
export function withOrganisation(entries: string[], on: boolean): string[] {
  const without = entries.filter((entry) => entry !== ORGANISATION);
  return on ? [...without, ORGANISATION] : without;
}

/**
 * The order to show for `kind`: the stored one, with any login it does not
 * name yet at its end (a login added in another tab).
 */
export function orderOf(list: LoginList, kind: string): string[] {
  const own = list.logins.filter((login) => login.kind === kind).map((login) => login.id);
  const stored = (list.orders[kind] ?? []).filter(
    (entry) => entry === ORGANISATION || own.includes(entry),
  );
  return [...stored, ...own.filter((id) => !stored.includes(id))];
}

// -- words ----------------------------------------------------------------------

const STATES: Record<LoginState, Message> = {
  ok: msg('account.logins.states.ok'),
  out: msg('account.logins.states.out'),
  rejected: msg('account.logins.states.rejected'),
  unreadable: msg('account.logins.states.unreadable'),
};

export function stateLabel(state: LoginState): string {
  return STATES[state] ? translate(STATES[state]) : state;
}

/**
 * The state of `login` as Account › Logins shows it: "Out until Tue 15:05 (in 2 h 5 min)" for
 * a login at its usage limit, else its state's label. A login whose time has come shows "Ready"
 * (the server says `ok` again from then on).
 */
export function loginStateText(login: Pick<Login, 'state' | 'out_until'>, now: number = Date.now()): string {
  if (login.state === 'out' && login.out_until) {
    if (Date.parse(login.out_until) <= now) return translate(STATES.ok);
    return translate(msg('account.logins.outUntil', { clock: formatClock(login.out_until), in: formatIn(login.out_until, now) }));
  }
  return stateLabel(login.state);
}

const WINDOWS: Record<string, Message> = {
  five_hour: msg('account.logins.windows.five_hour'),
  seven_day: msg('account.logins.windows.seven_day'),
  seven_day_opus: msg('account.logins.windows.seven_day_opus'),
  seven_day_sonnet: msg('account.logins.windows.seven_day_sonnet'),
};

export function windowLabel(name: string): string {
  return WINDOWS[name] ? translate(WINDOWS[name]) : name;
}

export function formatUtilization(utilization: number): string {
  return formatter().number(Math.round(utilization) / 100, { style: 'percent' });
}

/** "resets in 2 h 5 min", "resets in 3 d 4 h", or "" with no time. */
export function formatReset(resetsAt: string | null, now: number = Date.now()): string {
  if (!resetsAt) return '';
  return translate(msg('account.logins.resets', { in: formatIn(resetsAt, now) }));
}

/** "in 5 min", "in 2 h 5 min", "in 3 d 4 h". */
export function formatIn(at: string, now: number = Date.now()): string {
  const minutes = Math.max(0, Math.round((Date.parse(at) - now) / 60000));
  if (minutes < 60) return translate(msg('shell.time.inMinutes', { minutes }));
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return translate(msg('shell.time.inHoursMinutes', { hours, minutes: minutes % 60 }));
  return translate(msg('shell.time.inDaysHours', { days: Math.floor(hours / 24), hours: hours % 24 }));
}

/** The day and the time of `at`, in the person's own time zone: "Tue 15:05". */
export function formatClock(at: string): string {
  return formatter().dateTime(new Date(at), { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}

/** "read just now", "read 5 min ago", "read 3 h ago". */
export function formatReadAt(readAt: string, now: number = Date.now()): string {
  const minutes = Math.max(0, Math.floor((now - Date.parse(readAt)) / 60000));
  if (minutes < 1) return translate(msg('account.logins.readNow'));
  if (minutes < 60) return translate(msg('account.logins.readMinutes', { minutes }));
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return translate(msg('account.logins.readHours', { hours }));
  return translate(msg('account.logins.readDays', { days: Math.floor(hours / 24) }));
}

export function extraUsageLabel(extra: boolean | null): string {
  if (extra === null) return '';
  return extra ? translate(msg('account.logins.extraOn')) : translate(msg('account.logins.extraOff'));
}
