/**
 * A tool call the agent asked the user to confirm (the stream's `confirmation`
 * event, core `services/agent/confirmation.py`). Nothing ran: the user approves
 * it (the call runs as the turn that asked) or declines it, once, at
 * `POST /api/chat/confirmations/{id}`.
 */

export type ToolConfirmationState =
  | 'pending'
  | 'sending'
  | 'done'
  | 'failed'
  | 'declined'
  | 'expired';

export interface ToolConfirmation {
  id: string;
  tool: string;
  summary: string;
  arguments: Record<string, unknown>;
  conversationId: string;
  state: ToolConfirmationState;
  detail?: string;
}

const ID_RE = /^[0-9a-f]{32}$/;

/** The confirmation of a stream event, or null when the event is not one. */
export function parseConfirmation(
  payload: Record<string, unknown>,
  conversationId: string,
): ToolConfirmation | null {
  if (payload.event !== 'confirmation') return null;
  const raw = payload.confirmation;
  if (!raw || typeof raw !== 'object') return null;
  const value = raw as Record<string, unknown>;
  const id = typeof value.id === 'string' ? value.id : '';
  if (!ID_RE.test(id)) return null;
  const args =
    value.arguments && typeof value.arguments === 'object' && !Array.isArray(value.arguments)
      ? (value.arguments as Record<string, unknown>)
      : {};
  return {
    id,
    tool: typeof value.tool === 'string' ? value.tool : 'tool',
    summary: typeof value.summary === 'string' ? value.summary : '',
    arguments: args,
    conversationId,
    state: 'pending',
  };
}

/** Add a confirmation once (a replayed event keeps the first). */
export function withConfirmation(
  list: ToolConfirmation[],
  item: ToolConfirmation,
): ToolConfirmation[] {
  return list.some((c) => c.id === item.id) ? list : [...list, item];
}

/** The state an answer of the server leaves a confirmation in. */
export function answeredState(
  approve: boolean,
  status: number,
  body: unknown,
): Pick<ToolConfirmation, 'state' | 'detail'> {
  if (status === 404) {
    return { state: 'expired', detail: 'No longer pending. Ask again in the chat.' };
  }
  const value = body && typeof body === 'object' ? (body as Record<string, unknown>) : {};
  if (status < 200 || status >= 300) {
    const detail = typeof value.detail === 'string' ? value.detail : `Refused (${status}).`;
    return { state: 'failed', detail };
  }
  if (!approve || value.status === 'declined') return { state: 'declined' };
  if (value.status === 'done') return { state: 'done' };
  const result = value.result as Record<string, unknown> | undefined;
  const error =
    (typeof value.error === 'string' && value.error) ||
    (result && typeof result.error === 'string' && result.error) ||
    'The action failed.';
  return { state: 'failed', detail: error };
}

/** The arguments shown under the summary, one `name: value` per line. */
export function argumentLines(args: Record<string, unknown>): string[] {
  return Object.entries(args)
    // ``user_id`` is the person asking: the one who answers.
    .filter(([k]) => k !== 'user_id')
    .filter(([, v]) => v !== '' && v !== null && v !== undefined && v !== false)
    .map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`);
}
