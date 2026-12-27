import { msg, UserError, type Text } from '@/i18n/message';
import { announceViewRefusal, isViewRefusal, viewRefusalMessage } from './view-model';

const RATE_LIMIT_RE = /error code:\s*429|rate[- ]limited|temporarily rate-limited/i;
const CONTEXT_WINDOW_RE =
  /contextwindowexceeded|context window|maximum context length/i;
const RAW_PROVIDER_RE =
  /encountered an error while processing your request|error code:\s*\d+|provider returned error/i;

/**
 * One-line chat error. Never show raw OpenRouter JSON in the bubble: a provider's dump becomes a
 * message of the catalog; any other answer is returned as it is.
 */
export function humanizeChatProviderError(content: string): Text {
  const raw = (content || '').trim();
  if (!raw) return raw;
  if (CONTEXT_WINDOW_RE.test(raw)) {
    return msg('chat.providerError.contextWindow');
  }
  const looksDumped =
    RAW_PROVIDER_RE.test(raw) &&
    (raw.includes('{') || raw.includes("'error'") || raw.includes('"error"') || RATE_LIMIT_RE.test(raw));
  if (!looksDumped && !RATE_LIMIT_RE.test(raw)) return raw;
  if (RATE_LIMIT_RE.test(raw)) {
    return msg('chat.providerError.rateLimited');
  }
  return msg('chat.providerError.failed');
}

/**
 * The failure of a chat request the server answered with an error: the message of the view's refusal
 * ("Read-only: …", "Outside this view: …"), which the banner announces as it does for every other call
 * (the chat sends with `fetch`, not `authFetch`), else the status.
 */
export async function chatResponseError(response: Response): Promise<Error> {
  const refusal = await viewRefusalMessage(response);
  if (refusal) {
    announceViewRefusal(refusal);
    return new Error(refusal);
  }
  return new UserError(msg('chat.providerError.status', { status: response.status }));
}

/** What the bubble says when a request failed: a view's refusal as the server wrote it, any other failure with
 *  the advice to try again. */
export function chatFailureText(message: string): Text {
  if (isViewRefusal(message)) return `🔒 ${message}`;
  return msg('chat.providerError.failure', { message });
}
