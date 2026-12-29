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

/** The API's words for a failure, else ours. */
export function connectionsErrorText(error: unknown, fallback: Message): Text {
  return error instanceof ConnectionsError ? error.text : fallback;
}

async function answer(response: Response, fallback: Message): Promise<Response> {
  if (response.ok) return response;
  if (response.status === 409) throw new ConnectionsError(msg('connections.errors.tooMany'));
  if (response.status === 503) throw new ConnectionsError(msg('connections.errors.unavailable'));
  const body = await response.json().catch(() => null);
  throw new ConnectionsError(typeof body?.detail === 'string' ? body.detail : fallback);
}

const BASE = '/api/iam/connections';

export async function listConnections(fetcher: Fetcher = authFetch): Promise<Connection[]> {
  return (await answer(await fetcher(BASE), msg('connections.errors.load'))).json();
}

/** The person's connection to a table, made now or found. */
export async function connectTable(
  { workspaceId, namespace, table }: ConnectedTable,
  fetcher: Fetcher = authFetch,
): Promise<ConnectionMade> {
  const response = await fetcher(BASE, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workspace_id: workspaceId, namespace, table }),
  });
  return (await answer(response, msg('connections.errors.connect'))).json();
}

/** A new password for the same table: the one before stops at once. */
export async function regeneratePassword(id: string, fetcher: Fetcher = authFetch): Promise<ConnectionMade> {
  const response = await fetcher(`${BASE}/${encodeURIComponent(id)}/password`, { method: 'POST' });
  return (await answer(response, msg('connections.errors.regenerate'))).json();
}

export async function deleteConnection(id: string, fetcher: Fetcher = authFetch): Promise<void> {
  await answer(await fetcher(`${BASE}/${encodeURIComponent(id)}`, { method: 'DELETE' }), msg('connections.errors.delete'));
}
