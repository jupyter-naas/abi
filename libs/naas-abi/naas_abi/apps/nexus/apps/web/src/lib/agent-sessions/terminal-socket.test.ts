// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import {
  MAX_RETRIES,
  STABLE_MS,
  TERMINAL_MESSAGE_BYTES,
  TerminalConnection,
  clampSize,
  closeOutcome,
  parseControl,
  retryDelay,
  terminalEndLabel,
  terminalSocketUrl,
  type SocketLike,
  type TerminalConnectionOptions,
  type TerminalConnectionState,
} from './terminal-socket';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

class FakeSocket implements SocketLike {
  binaryType = 'blob';
  readyState = 0;
  sent: Array<string | Uint8Array> = [];
  closedWith: number | null = null;
  onopen: ((event: unknown) => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: { code: number; reason: string }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;

  constructor(readonly url: string) {}

  send(data: string | ArrayBufferLike | ArrayBufferView): void {
    if (typeof data === 'string') this.sent.push(data);
    else if (ArrayBuffer.isView(data)) this.sent.push(new Uint8Array(data.buffer, data.byteOffset, data.byteLength).slice());
    else this.sent.push(new Uint8Array(data));
  }

  close(code?: number): void {
    this.closedWith = code ?? 1000;
    this.readyState = 3;
  }

  open(): void {
    this.readyState = 1;
    this.onopen?.({});
  }

  text(message: unknown): void {
    this.onmessage?.({ data: JSON.stringify(message) });
  }

  bytes(text: string): void {
    this.onmessage?.({ data: new TextEncoder().encode(text).buffer });
  }

  drop(code: number): void {
    this.readyState = 3;
    this.onclose?.({ code, reason: '' });
  }
}

function harness(overrides: Partial<TerminalConnectionOptions> = {}) {
  const sockets: FakeSocket[] = [];
  const timers: Array<{ run: () => void; ms: number }> = [];
  const states: TerminalConnectionState[] = [];
  const screen: string[] = [];
  const ended: string[] = [];
  const statuses: unknown[] = [];
  const attaches = { count: 0 };
  const stillTakenOver = vi.fn(async () => true);
  const clock = { ms: 0 };
  const connection = new TerminalConnection({
    url: ({ cols, rows }) => terminalSocketUrl('https://api.example.test', 's-1', cols, rows),
    size: () => ({ cols: 80, rows: 24 }),
    openSocket: (url) => {
      const socket = new FakeSocket(url);
      sockets.push(socket);
      return socket;
    },
    stillTakenOver,
    onBytes: (bytes) => screen.push(new TextDecoder().decode(bytes)),
    onStatus: (status) => statuses.push(status),
    onState: (state) => states.push(state),
    onAttach: () => {
      attaches.count += 1;
    },
    onEnded: (reason) => ended.push(reason),
    setTimer: (run, ms) => {
      timers.push({ run, ms });
      return timers.length;
    },
    clearTimer: () => undefined,
    now: () => clock.ms,
    ...overrides,
  });
  /** Run the next retry timer and let its session read settle. */
  const retry = async () => {
    const timer = timers.shift();
    if (!timer) throw new Error('no retry is waiting');
    timer.run();
    await Promise.resolve();
    await Promise.resolve();
    return timer.ms;
  };
  const status = (socket: FakeSocket) => socket.text({ type: 'status', state: 'taken_over', writer: true, holder: 'u' });
  return { connection, sockets, timers, states, screen, ended, statuses, attaches, stillTakenOver, retry, clock, status };
}

describe('terminalSocketUrl', () => {
  it('uses ws/wss on the API host, keeps its path and puts the size in the query', () => {
    expect(terminalSocketUrl('https://api.example.test', 's-1', 100, 30)).toBe(
      'wss://api.example.test/api/agent-sessions/s-1/terminal?cols=100&rows=30',
    );
    expect(terminalSocketUrl('http://localhost:9879/', 'a/b', 80, 24)).toBe(
      'ws://localhost:9879/api/agent-sessions/a%2Fb/terminal?cols=80&rows=24',
    );
    expect(terminalSocketUrl('https://example.test/nexus-api', 's', 5000, 0)).toBe(
      'wss://example.test/nexus-api/api/agent-sessions/s/terminal?cols=1000&rows=1',
    );
    // A relative API URL: on the page's host.
    expect(terminalSocketUrl('', 's', 80, 24, 'https://nexus.example.test/workspace/w/agent-sessions/s')).toBe(
      'wss://nexus.example.test/api/agent-sessions/s/terminal?cols=80&rows=24',
    );
  });

  it('keeps a size the service takes', () => {
    expect([clampSize(0), clampSize(80.7), clampSize(5000), clampSize(Number.NaN)]).toEqual([1, 80, 1000, 1]);
  });
});

describe('control messages and closes', () => {
  it('reads the service\'s control messages, and nothing else', () => {
    expect(parseControl('{"type":"status","state":"taken_over","writer":true,"holder":"u"}')).toEqual({
      type: 'status',
      state: 'taken_over',
      writer: true,
      holder: 'u',
    });
    expect(parseControl('{"type":"ended","reason":"tui_exit"}')).toEqual({ type: 'ended', reason: 'tui_exit' });
    expect(parseControl('{"type":"error","code":"INVALID_REQUEST","message":"no"}')).toMatchObject({ code: 'INVALID_REQUEST' });
    expect(parseControl('{"type":"other"}')).toBeNull();
    expect(parseControl('not json')).toBeNull();
    expect(parseControl('3')).toBeNull();
  });

  it('tries again after a drop, and not after an end the service chose', () => {
    expect(closeOutcome(1006)).toEqual({ retry: true });
    expect(closeOutcome(1001)).toEqual({ retry: true });
    expect(closeOutcome(1011)).toEqual({ retry: true });
    expect(closeOutcome(1012)).toEqual({ retry: true });
    expect(closeOutcome(1008)).toEqual({ retry: false, reason: 'access' });
    expect(closeOutcome(1009)).toEqual({ retry: false, reason: 'too_large' });
    expect(closeOutcome(1000)).toEqual({ retry: false, reason: '' });
    expect([1, 2, 3, 4, 5, 6].map(retryDelay)).toEqual([1000, 2000, 4000, 8000, 10000, 10000]);
  });

  it('says why the terminal ended', () => {
    expect(terminalEndLabel('button')).toBe('The terminal was given back to the agent.');
    expect(terminalEndLabel('tui_exit')).toContain('exited');
    expect(terminalEndLabel('access')).toBe('Your access to this terminal ended.');
    expect(terminalEndLabel('lost')).toBe('The connection to the terminal was lost.');
    expect(terminalEndLabel('strange')).toBe('The terminal ended (strange).');
  });
});

describe('TerminalConnection', () => {
  it('passes bytes both ways and sends the control messages', () => {
    const h = harness();
    h.connection.start();
    const socket = h.sockets[0];
    expect(socket.url).toBe('wss://api.example.test/api/agent-sessions/s-1/terminal?cols=80&rows=24');
    expect(socket.binaryType).toBe('arraybuffer');
    // Nothing goes before the socket opens.
    expect(h.connection.send(new Uint8Array([104]))).toBe(false);
    socket.open();
    expect(h.states).toEqual(['connecting', 'open']);
    expect(h.attaches.count).toBe(1);
    socket.text({ type: 'status', state: 'taken_over', writer: false, holder: 'u-1' });
    expect(h.statuses).toEqual([{ type: 'status', state: 'taken_over', writer: false, holder: 'u-1' }]);
    socket.bytes('> ');
    expect(h.screen).toEqual(['> ']);
    expect(h.connection.send(new TextEncoder().encode('ls\r'))).toBe(true);
    h.connection.resize(120, 5000);
    h.connection.takeKeyboard();
    h.connection.giveBack();
    expect(new TextDecoder().decode(socket.sent[0] as Uint8Array)).toBe('ls\r');
    expect(socket.sent.slice(1)).toEqual([
      '{"type":"resize","cols":120,"rows":1000}',
      '{"type":"take_keyboard"}',
      '{"type":"give_back"}',
    ]);
  });

  it('cuts a paste over the limit into messages the service takes', () => {
    const h = harness();
    h.connection.start();
    h.sockets[0].open();
    h.connection.send(new Uint8Array(TERMINAL_MESSAGE_BYTES * 2 + 3));
    expect(h.sockets[0].sent.map((m) => (m as Uint8Array).byteLength)).toEqual([TERMINAL_MESSAGE_BYTES, TERMINAL_MESSAGE_BYTES, 3]);
  });

  it('ends with the reason of the ended message', () => {
    const h = harness();
    h.connection.start();
    h.sockets[0].open();
    h.sockets[0].text({ type: 'ended', reason: 'button' });
    h.sockets[0].drop(1000);
    expect(h.ended).toEqual(['button']);
    expect(h.states.at(-1)).toBe('ended');
    expect(h.timers).toHaveLength(0);
  });

  it('connects again after a network drop, once the session is still taken over', async () => {
    const h = harness();
    h.connection.start();
    h.sockets[0].open();
    h.sockets[0].drop(1006);
    expect(h.states.at(-1)).toBe('reconnecting');
    expect(await h.retry()).toBe(1000);
    expect(h.stillTakenOver).toHaveBeenCalledTimes(1);
    expect(h.sockets).toHaveLength(2);
    h.sockets[1].open();
    expect(h.attaches.count).toBe(2);
    expect(h.states.at(-1)).toBe('open');
    // Attached, and open for a while: a new drop starts the delays from the first again.
    h.status(h.sockets[1]);
    h.clock.ms += STABLE_MS;
    h.sockets[1].drop(1012);
    expect(await h.retry()).toBe(1000);
    expect(h.ended).toEqual([]);
  });

  it('counts a socket that the service closes at once as a try', async () => {
    const h = harness();
    h.connection.start();
    const delays: number[] = [];
    for (let attempt = 0; attempt < MAX_RETRIES; attempt += 1) {
      const socket = h.sockets.at(-1)!;
      socket.open();
      h.status(socket); // attached...
      h.clock.ms += 100;
      socket.drop(1011); // ...and closed at once
      delays.push(await h.retry());
    }
    expect(delays).toEqual([1000, 2000, 4000, 8000, 10000, 10000]);
    const last = h.sockets.at(-1)!;
    last.open();
    last.drop(1011);
    expect(h.ended).toEqual(['lost']);
    expect(h.sockets).toHaveLength(MAX_RETRIES + 1);
  });

  it('does not attach again for ever when each socket is detached as slow at once', async () => {
    const h = harness();
    h.connection.start();
    for (let attempt = 0; attempt < MAX_RETRIES; attempt += 1) {
      const socket = h.sockets.at(-1)!;
      socket.open();
      h.status(socket);
      socket.text({ type: 'ended', reason: 'slow' });
      await h.retry();
    }
    const last = h.sockets.at(-1)!;
    last.open();
    last.text({ type: 'ended', reason: 'slow' });
    expect(h.ended).toEqual(['lost']);
  });

  it('stops when the session is not taken over any more', async () => {
    const h = harness();
    h.stillTakenOver.mockResolvedValueOnce(false);
    h.connection.start();
    h.sockets[0].open();
    h.sockets[0].drop(1006);
    await h.retry();
    expect(h.sockets).toHaveLength(1);
    expect(h.ended).toEqual(['not_taken_over']);
  });

  it('gives up after the tries in a row', async () => {
    const h = harness();
    h.connection.start();
    for (let attempt = 0; attempt < MAX_RETRIES; attempt += 1) {
      h.sockets.at(-1)!.drop(1006); // a refused handshake: no open
      await h.retry();
    }
    h.sockets.at(-1)!.drop(1006);
    expect(h.ended).toEqual(['lost']);
    expect(h.sockets).toHaveLength(MAX_RETRIES + 1);
  });

  it('ends at once when the access ended (1008) or a message was too large (1009)', () => {
    for (const [code, reason] of [
      [1008, 'access'],
      [1009, 'too_large'],
    ] as const) {
      const h = harness();
      h.connection.start();
      h.sockets[0].open();
      h.sockets[0].drop(code);
      expect(h.ended).toEqual([reason]);
      expect(h.timers).toHaveLength(0);
    }
  });

  it('attaches again at once when the service detached a slow tab', async () => {
    const h = harness();
    h.connection.start();
    h.sockets[0].open();
    h.sockets[0].text({ type: 'ended', reason: 'slow' });
    expect(h.sockets[0].closedWith).toBe(1000);
    expect(await h.retry()).toBe(0);
    expect(h.sockets).toHaveLength(2);
    expect(h.ended).toEqual([]);
  });

  it('closes its socket and tries nothing more once disposed', () => {
    const h = harness();
    h.connection.start();
    h.sockets[0].open();
    h.connection.dispose();
    expect(h.sockets[0].closedWith).toBe(1000);
    h.sockets[0].drop(1006);
    expect(h.timers).toHaveLength(0);
    expect(h.ended).toEqual([]);
  });
});
