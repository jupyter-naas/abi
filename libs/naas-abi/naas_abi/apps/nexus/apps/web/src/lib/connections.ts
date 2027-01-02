/**
 * Connections: a table read from Excel and Power BI (/api/iam/connections, services/connections in
 * the API). A connection is an address, the person's email and a password for that one table. The
 * API stores only a hash of the password, so it comes back once, when it is made.
 */
import { msg, type Message, type Text, TextError } from '@/i18n/message';
import { authFetch } from '@/stores/auth';

export type Connection = {
  id: string;
  workspace_id: string;
  namespace: string;
  table: string;
  address: string;
  username: string;
  created_at: string | null;
  expires_at: string | null;
  last_read_at: string | null;
  expired: boolean;
};

/** `password`: null when the table was connected already (it was shown then). */
export type ConnectionMade = { connection: Connection; password: string | null };

export type ConnectedTable = { workspaceId: string; namespace: string; table: string };

type Fetcher = (url: string, options?: RequestInit) => Promise<Response>;

export class ConnectionsError extends TextError {
  constructor(text: Text) {
    super(text);
    this.name = 'ConnectionsError';
  }
}

const BASE = '/api/iam/connections';

/** The answer, or a `ConnectionsError` in the API's words, else `fallback` (no network included). */
async function request<T>(fetcher: Fetcher, url: string, fallback: Message, options?: RequestInit): Promise<T> {
  let response: Response;
  let body;
  try {
    response = await fetcher(url, options);
    body = response.status === 204 ? null : await response.json().catch(() => null);
  } catch {
    throw new ConnectionsError(fallback);
  }
  if (response.ok) return body as T;
  if (response.status === 409) throw new ConnectionsError(msg('connections.errors.tooMany'));
  if (response.status === 503) throw new ConnectionsError(msg('connections.errors.unavailable'));
  throw new ConnectionsError(typeof body?.detail === 'string' ? body.detail : fallback);
}

export function listConnections(fetcher: Fetcher = authFetch): Promise<Connection[]> {
  return request(fetcher, BASE, msg('connections.errors.load'));
}

/** The person's connection to a table, made now or found. */
export function connectTable(
  { workspaceId, namespace, table }: ConnectedTable,
  fetcher: Fetcher = authFetch,
): Promise<ConnectionMade> {
  return request(fetcher, BASE, msg('connections.errors.connect'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workspace_id: workspaceId, namespace, table }),
  });
}

/** A new password for the same table: the one before stops at once. */
export function regeneratePassword(id: string, fetcher: Fetcher = authFetch): Promise<ConnectionMade> {
  const url = `${BASE}/${encodeURIComponent(id)}/password`;
  return request(fetcher, url, msg('connections.errors.regenerate'), { method: 'POST' });
}

export function deleteConnection(id: string, fetcher: Fetcher = authFetch): Promise<void> {
  return request(fetcher, `${BASE}/${encodeURIComponent(id)}`, msg('connections.errors.delete'), { method: 'DELETE' });
}
