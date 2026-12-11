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
 * The state a reply of the server leaves a confirmation in. `phase` is what
 * was sent: the user's `answer` (`POST`, 202) or a status `poll` (`GET`).
 * `status` 0 is a network failure. `detail` is always set (undefined for
 * none), so a stale warning never outlives the state it described.
 *
 * Nothing unclear is ever reported as a failed action: the action may still be
 * running, and a user told it failed asks again (it would run twice).
 * - A timeout, a network failure or a 5xx: `unknown`.
 * - On a poll, any other refusal (401 when the session expired, 403, 429, a
 *   404 after a server restart): `unknown`, and the card keeps polling.
 * - On an answer, a refusal (403, 429...) means nothing ran: the card stays
 *   `pending` and says why; a 404 means it is no longer pending (`expired`).
 */
export function answeredState(
  status: number,
  body: unknown,
  phase: 'answer' | 'poll' = 'answer',
): Pick<ToolConfirmation, 'state' | 'detail'> {
  const value = body && typeof body === 'object' ? (body as Record<string, unknown>) : {};
  if (status === 0 || status === 408 || status >= 500) {
    return { state: 'unknown', detail: UNKNOWN_DETAIL };
  }
  if (status < 200 || status >= 300) {
    if (phase === 'poll') return { state: 'unknown', detail: UNKNOWN_DETAIL };
    if (status === 404) {
      return { state: 'expired', detail: 'No longer pending. Ask again in the chat.' };
    }
    const reason = typeof value.detail === 'string' ? value.detail : `Refused (${status}).`;
    return { state: 'pending', detail: `Your answer was not taken: ${reason}` };
  }
  switch (value.status) {
    case 'pending':
      return { state: 'pending', detail: undefined };
    case 'running':
      return { state: 'running', detail: undefined };
    case 'declined':
      return { state: 'declined', detail: undefined };
    case 'done':
      return { state: 'done', detail: undefined };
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
