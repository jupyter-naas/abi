/**
 * A tool call the agent asked the user to confirm (the stream's `confirmation`
 * event, core `services/agent/confirmation.py`). Nothing ran: the user approves
 * it (the call runs as the turn that asked) or declines it, once, at
 * `POST /api/chat/confirmations/{id}`.
 */

export type ToolConfirmationState =
  | 'pending'
  | 'sending'
  | 'running'
  | 'unknown'
  | 'done'
  | 'failed'
  | 'declined'
  | 'expired';

/** States the card polls `GET /api/chat/confirmations/{id}` in. */
export const UNSETTLED: ReadonlySet<ToolConfirmationState> = new Set(['running', 'unknown']);

const UNKNOWN_DETAIL =
  'No clear answer from the server: the action may still be running. Do not ask again yet.';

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

/**
 * The state a reply of the server leaves a confirmation in: the answer
 * (`POST`, 202) or a status read (`GET`). `status` 0 is a network failure.
 * A timeout, a network failure or a 5xx says nothing about the action, which
 * may still be running: `unknown`, never `failed`.
 */
export function answeredState(
  status: number,
  body: unknown,
): Pick<ToolConfirmation, 'state' | 'detail'> {
  if (status === 404) {
    return { state: 'expired', detail: 'No longer pending. Ask again in the chat.' };
  }
  if (status === 0 || status === 408 || status >= 500) {
    return { state: 'unknown', detail: UNKNOWN_DETAIL };
  }
  const value = body && typeof body === 'object' ? (body as Record<string, unknown>) : {};
  if (status < 200 || status >= 300) {
    const detail = typeof value.detail === 'string' ? value.detail : `Refused (${status}).`;
    return { state: 'failed', detail };
  }
  switch (value.status) {
    case 'pending':
      return { state: 'pending' };
    case 'running':
      return { state: 'running' };
    case 'declined':
      return { state: 'declined' };
    case 'done':
      return { state: 'done' };
    case 'failed': {
      const result = value.result as Record<string, unknown> | undefined;
      const error =
        (typeof value.error === 'string' && value.error) ||
        (result && typeof result.error === 'string' && result.error) ||
        'The action failed.';
      return { state: 'failed', detail: error };
    }
    default:
      return { state: 'unknown', detail: UNKNOWN_DETAIL };
  }
}

/** The arguments shown under the summary, one `name: value` per line. */
export function argumentLines(args: Record<string, unknown>): string[] {
  return Object.entries(args)
    // ``user_id`` is the person asking: the one who answers.
    .filter(([k]) => k !== 'user_id')
    .filter(([, v]) => v !== '' && v !== null && v !== undefined && v !== false)
    .map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`);
}
