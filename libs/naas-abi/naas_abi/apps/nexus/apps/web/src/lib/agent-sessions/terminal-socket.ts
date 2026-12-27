/**
 * One browser tab on a taken-over session's terminal: the WebSocket
 * `/api/agent-sessions/{id}/terminal` (signed in with the session cookie, as the Socket.IO
 * client is).
 *
 * The wire: a binary message is terminal bytes, both ways. A text message is one JSON
 * control message: `resize`, `take_keyboard` and `give_back` from the tab; `status` (the
 * state, whether this tab is the writer, the holder), `ended` (why the terminal ended) and
 * `error` to the tab. The service closes with 1000 after `ended`, 1008 when the caller's
 * access ended, 1009 for a message over the limit, 1011 for a failure.
 *
 * After a drop (no `ended`: the network, a restart of the API) the tab connects again: 1 s,
 * then twice as long each time, up to 10 s, at most `MAX_RETRIES` times in a row. The count
 * goes back to 0 only when a socket got its `status` and stayed open `STABLE_MS`: a socket
 * that opens and closes at once (a 1011, an `ended: slow` each time) counts as a try. A browser
 * does not see why a handshake was refused, so before it tries again it asks the page
 * whether the session is still taken over (`stillTakenOver`). The service then sends the
 * current screen again.
 *
 * This module keeps no terminal byte: it passes them on.
 */
import { msg, translate } from '@/i18n/message';
import { AGENT_SESSIONS_API } from './api';

/** The largest message, both ways (the service closes with 1009 above it). */
export const TERMINAL_MESSAGE_BYTES = 1024 * 1024;
export const FIRST_RETRY_MS = 1_000;
export const MAX_RETRY_MS = 10_000;
export const MAX_RETRIES = 6;
/** How long a socket stays open after its `status` before the tries count from 0 again. */
export const STABLE_MS = 5_000;

export const CLOSE_NORMAL = 1000;
export const CLOSE_POLICY = 1008;
export const CLOSE_TOO_LARGE = 1009;

export type TerminalConnectionState = 'connecting' | 'open' | 'reconnecting' | 'ended';

export interface TerminalStatusMessage {
  type: 'status';
  state: string;
  writer: boolean;
  holder: string;
}

export interface TerminalEndedMessage {
  type: 'ended';
  reason: string;
}

export interface TerminalErrorMessage {
  type: 'error';
  code: string;
  message: string;
}

export type TerminalControlMessage = TerminalStatusMessage | TerminalEndedMessage | TerminalErrorMessage;

/** The socket's URL: the API's host with `ws`/`wss`, the size of the tab in the query. A
 *  relative API URL is read against `base` (the page's URL). */
export function terminalSocketUrl(apiUrl: string, sessionId: string, cols: number, rows: number, base?: string): string {
  const url = new URL(apiUrl || '/', base);
  // The API's URL may have a path (`https://host/prefix`): keep it.
  const prefix = url.pathname.replace(/\/+$/, '');
  url.pathname = `${prefix}${AGENT_SESSIONS_API}/${encodeURIComponent(sessionId)}/terminal`;
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  url.search = `?cols=${clampSize(cols)}&rows=${clampSize(rows)}`;
  url.hash = '';
  return url.toString();
}

/** A size the service takes: 1 to 1000 columns or rows. */
export function clampSize(value: number): number {
  if (!Number.isFinite(value)) return 1;
  return Math.min(1000, Math.max(1, Math.floor(value)));
}

/** One control message from the service, or null for text that is not one. */
export function parseControl(text: string): TerminalControlMessage | null {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return null;
  }
  if (!value || typeof value !== 'object') return null;
  const message = value as Record<string, unknown>;
  switch (message.type) {
    case 'status':
      return {
        type: 'status',
        state: typeof message.state === 'string' ? message.state : '',
        writer: message.writer === true,
        holder: typeof message.holder === 'string' ? message.holder : '',
      };
    case 'ended':
      return { type: 'ended', reason: typeof message.reason === 'string' ? message.reason : '' };
    case 'error':
      return {
        type: 'error',
        code: typeof message.code === 'string' ? message.code : 'ERROR',
        message: typeof message.message === 'string' ? message.message : '',
      };
    default:
      return null;
  }
}

/** Why the terminal ended (an `ended` message's reason, or the close), in words. */
export function terminalEndLabel(reason: string): string {
  switch (reason) {
    case 'button':
      return translate(msg('agentSessions.terminal.end.givenBack'));
    case 'tui_exit':
      return translate(msg('agentSessions.terminal.end.exited'));
    case 'no_browser':
      return translate(msg('agentSessions.terminal.end.noTab'));
    case 'engine_stop':
      return translate(msg('agentSessions.terminal.end.engineStopped'));
    case 'close':
      return translate(msg('agentSessions.terminal.end.sessionClosed'));
    case 'error':
      return translate(msg('agentSessions.terminal.end.failed'));
    case 'access':
      return translate(msg('agentSessions.terminal.end.accessEnded'));
    case 'too_large':
      return translate(msg('agentSessions.terminal.end.tooLarge'));
    case 'lost':
      return translate(msg('agentSessions.terminal.end.lost'));
    case 'not_taken_over':
      return translate(msg('agentSessions.terminal.end.notTakenOver'));
    default:
      return reason ? translate(msg('agentSessions.terminal.end.endedReason', { reason })) : translate(msg('agentSessions.terminal.end.ended'));
  }
}

/** The service detaches a tab that reads too slowly, or one that it detached itself: it may
 *  attach again and get the current screen. */
const ATTACH_AGAIN = new Set(['slow', 'detached']);

/** The delay before try `attempt` (1, 2, ...). */
export function retryDelay(attempt: number): number {
  return Math.min(MAX_RETRY_MS, FIRST_RETRY_MS * 2 ** Math.max(0, attempt - 1));
}

/** What a close without an `ended` message means: try again, or end with a reason. */
export function closeOutcome(code: number): { retry: true } | { retry: false; reason: string } {
  if (code === CLOSE_POLICY) return { retry: false, reason: 'access' };
  if (code === CLOSE_TOO_LARGE) return { retry: false, reason: 'too_large' };
  // 1000 with no `ended`: the service ended the socket on purpose, with no reason given.
  if (code === CLOSE_NORMAL) return { retry: false, reason: '' };
  // 1001 (going away), 1006 (dropped), 1011 (a failure), 1012 (restart), 1013 (try later).
  return { retry: true };
}

/** The part of `WebSocket` the connection uses (a test gives a fake). */
export interface SocketLike {
  binaryType: string;
  readonly readyState: number;
  onopen: ((event: unknown) => void) | null;
  onmessage: ((event: { data: unknown }) => void) | null;
  onclose: ((event: { code: number; reason: string }) => void) | null;
  onerror: ((event: unknown) => void) | null;
  send(data: string | ArrayBufferLike | ArrayBufferView): void;
  close(code?: number, reason?: string): void;
}

export interface TerminalConnectionOptions {
  /** The socket's URL for the tab's size now. */
  url: (size: { cols: number; rows: number }) => string;
  size: () => { cols: number; rows: number };
  openSocket?: (url: string) => SocketLike;
  /** Before a retry: whether the session is still taken over (a read of it). */
  stillTakenOver: () => Promise<boolean>;
  onBytes: (bytes: Uint8Array) => void;
  onStatus: (status: TerminalStatusMessage) => void;
  onError?: (error: TerminalErrorMessage) => void;
  onState: (state: TerminalConnectionState) => void;
  /** Each new socket: the service sends the screen again (the tab clears its own first). */
  onAttach?: () => void;
  /** The terminal ended for this tab; `reason` as `terminalEndLabel` takes it. */
  onEnded: (reason: string) => void;
  setTimer?: (run: () => void, ms: number) => unknown;
  clearTimer?: (timer: unknown) => void;
  /** The clock, in ms (a test gives its own). */
  now?: () => number;
}

const OPEN = 1;

/** One tab's socket, with its retries. `start` once; `dispose` when the tab goes. */
export class TerminalConnection {
  private socket: SocketLike | null = null;
  private timer: unknown = null;
  private attempts = 0;
  /** When the current socket got its first `status` (null: not yet). */
  private attachedAt: number | null = null;
  private ended = false;
  private disposed = false;
  private readonly options: TerminalConnectionOptions;

  constructor(options: TerminalConnectionOptions) {
    this.options = options;
  }

  start(): void {
    this.connect();
  }

  /** Terminal bytes typed in this tab (dropped by the service when this tab is not the writer). */
  send(bytes: Uint8Array): boolean {
    if (!this.socket || this.socket.readyState !== OPEN || bytes.byteLength === 0) return false;
    for (let at = 0; at < bytes.byteLength; at += TERMINAL_MESSAGE_BYTES) {
      this.socket.send(bytes.subarray(at, at + TERMINAL_MESSAGE_BYTES));
    }
    return true;
  }

  resize(cols: number, rows: number): void {
    this.control({ type: 'resize', cols: clampSize(cols), rows: clampSize(rows) });
  }

  takeKeyboard(): void {
    this.control({ type: 'take_keyboard' });
  }

  /** Give the terminal back to the agent, from this tab. */
  giveBack(): void {
    this.control({ type: 'give_back' });
  }

  dispose(): void {
    this.disposed = true;
    this.clearRetry();
    const socket = this.socket;
    this.socket = null;
    if (socket) {
      socket.onclose = null;
      socket.onmessage = null;
      socket.onerror = null;
      socket.onopen = null;
      socket.close(CLOSE_NORMAL);
    }
  }

  private control(message: Record<string, unknown>): void {
    if (this.socket && this.socket.readyState === OPEN) this.socket.send(JSON.stringify(message));
  }

  private connect(): void {
    if (this.disposed || this.ended) return;
    this.options.onState(this.attempts === 0 ? 'connecting' : 'reconnecting');
    const open = this.options.openSocket ?? ((url: string) => new WebSocket(url) as unknown as SocketLike);
    let socket: SocketLike;
    try {
      socket = open(this.options.url(this.options.size()));
    } catch {
      this.retryOrEnd();
      return;
    }
    this.socket = socket;
    this.attachedAt = null;
    socket.binaryType = 'arraybuffer';
    let opened = false;
    socket.onopen = () => {
      // Not a reset of the tries: a socket that the service closes at once must not be tried
      // again for ever (`retryOrEnd`).
      opened = true;
      this.options.onAttach?.();
      this.options.onState('open');
    };
    socket.onmessage = (event) => this.receive(event.data);
    socket.onerror = () => undefined;
    socket.onclose = (event) => {
      if (this.socket !== socket) return;
      this.socket = null;
      if (this.disposed || this.ended) return;
      const outcome = opened ? closeOutcome(event.code) : ({ retry: true } as const);
      if (outcome.retry) this.retryOrEnd();
      else this.end(outcome.reason);
    };
  }

  private receive(data: unknown): void {
    // Not `instanceof`: a buffer of another realm (a frame, a worker) is one too.
    if (Object.prototype.toString.call(data) === '[object ArrayBuffer]') {
      this.options.onBytes(new Uint8Array(data as ArrayBuffer));
      return;
    }
    if (ArrayBuffer.isView(data)) {
      this.options.onBytes(new Uint8Array(data.buffer, data.byteOffset, data.byteLength));
      return;
    }
    if (typeof data !== 'string') return;
    const message = parseControl(data);
    if (!message) return;
    if (message.type === 'status') {
      if (this.attachedAt === null) this.attachedAt = this.now();
      this.options.onStatus(message);
    }
    else if (message.type === 'error') this.options.onError?.(message);
    else if (ATTACH_AGAIN.has(message.reason)) this.retryOrEnd(true);
    else this.end(message.reason);
  }

  private retryOrEnd(now = false): void {
    if (this.disposed || this.ended) return;
    const socket = this.socket;
    if (socket) {
      // An `ended` (slow) that asks for a new attach: this socket is done.
      this.socket = null;
      socket.onclose = null;
      socket.close(CLOSE_NORMAL);
    }
    // A socket that was attached for a while: this is a new drop, its tries count from 0.
    if (this.attachedAt !== null && this.now() - this.attachedAt >= STABLE_MS) this.attempts = 0;
    this.attachedAt = null;
    this.attempts += 1;
    if (this.attempts > MAX_RETRIES) {
      this.end('lost');
      return;
    }
    this.options.onState('reconnecting');
    const delay = now && this.attempts === 1 ? 0 : retryDelay(this.attempts);
    const setTimer = this.options.setTimer ?? ((run: () => void, ms: number) => setTimeout(run, ms));
    this.clearRetry();
    this.timer = setTimer(() => {
      this.timer = null;
      void this.options.stillTakenOver().then(
        (taken) => (taken ? this.connect() : this.end('not_taken_over')),
        () => this.connect(),
      );
    }, delay);
  }

  private now(): number {
    return (this.options.now ?? Date.now)();
  }

  private end(reason: string): void {
    if (this.ended || this.disposed) return;
    this.ended = true;
    this.clearRetry();
    this.options.onState('ended');
    this.options.onEnded(reason);
  }

  private clearRetry(): void {
    if (this.timer === null) return;
    const clearTimer = this.options.clearTimer ?? ((timer: unknown) => clearTimeout(timer as ReturnType<typeof setTimeout>));
    clearTimer(this.timer);
    this.timer = null;
  }
}
