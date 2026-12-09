// @vitest-environment jsdom
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { SocketLike } from '@/lib/agent-sessions/terminal-socket';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));

/** xterm.js, as the panel uses it. */
class FakeTerminal {
  cols = 80;
  rows = 24;
  options: { disableStdin?: boolean } = {};
  written: string[] = [];
  resets = 0;
  disposed = false;
  parent: HTMLElement | null = null;
  dataListener: ((data: string) => void) | null = null;
  binaryListener: ((data: string) => void) | null = null;
  resizeListener: ((size: { cols: number; rows: number }) => void) | null = null;
  open(parent: HTMLElement) {
    this.parent = parent;
  }
  write(data: Uint8Array | string) {
    this.written.push(typeof data === 'string' ? data : new TextDecoder().decode(data));
  }
  reset() {
    this.resets += 1;
    this.written = [];
  }
  focus() {}
  loadAddon() {}
  onData(listener: (data: string) => void) {
    this.dataListener = listener;
    return { dispose() {} };
  }
  onBinary(listener: (data: string) => void) {
    this.binaryListener = listener;
    return { dispose() {} };
  }
  onResize(listener: (size: { cols: number; rows: number }) => void) {
    this.resizeListener = listener;
    return { dispose() {} };
  }
  dispose() {
    this.disposed = true;
  }
}

const terminals: FakeTerminal[] = [];
vi.mock('./xterm-loader', () => ({
  loadXterm: async () => ({
    createTerminal: () => {
      const terminal = new FakeTerminal();
      terminals.push(terminal);
      return terminal;
    },
    createFit: () => ({ fit: () => undefined }),
  }),
}));

import { TerminalPanel } from './terminal-panel';

class FakeSocket implements SocketLike {
  binaryType = 'blob';
  readyState = 0;
  sent: Array<string | Uint8Array> = [];
  closed = false;
  onopen: ((event: unknown) => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: { code: number; reason: string }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;
  constructor(readonly url: string) {}
  send(data: string | ArrayBufferLike | ArrayBufferView) {
    this.sent.push(
      typeof data === 'string'
        ? data
        : ArrayBuffer.isView(data)
          ? new Uint8Array(data.buffer, data.byteOffset, data.byteLength).slice()
          : new Uint8Array(data),
    );
  }
  close() {
    this.closed = true;
    this.readyState = 3;
  }
}

let mounted: Mounted | null = null;
let sockets: FakeSocket[] = [];
const openSocket = (url: string) => {
  const socket = new FakeSocket(url);
  sockets.push(socket);
  return socket;
};

beforeEach(() => {
  sockets = [];
  terminals.length = 0;
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

async function serve(run: (socket: FakeSocket) => void) {
  await act(async () => run(sockets.at(-1)!));
}

const LEASE = { holder: 'user-1', since: '2026-12-09T10:05:00+00:00' };

async function mountPanel(onEnded = vi.fn(), stillTakenOver: () => Promise<boolean> = async () => true) {
  mounted = await mount(TerminalPanel, { sessionId: 's-1', lease: LEASE, stillTakenOver, onEnded, openSocket });
  await mounted.flush();
  return onEnded;
}

describe('TerminalPanel', () => {
  it('opens the socket at the terminal\'s size, shows the bytes and sends what the person types', async () => {
    await mountPanel();
    expect(terminals).toHaveLength(1);
    const terminal = terminals[0];
    expect(terminal.parent?.className).toBe('agent-session-terminal-screen');
    expect(sockets[0].url).toBe('wss://api.example.test/api/agent-sessions/s-1/terminal?cols=80&rows=24');
    expect(mounted!.host.textContent).toContain('Connecting…');
    expect(mounted!.host.textContent).toContain('Taken over since');
    // No input before the service says this tab is the writer.
    expect(terminal.options.disableStdin).toBe(true);

    await serve((socket) => {
      socket.readyState = 1;
      socket.onopen?.({});
      socket.onmessage?.({ data: '{"type":"status","state":"taken_over","writer":true,"holder":"user-1"}' });
      socket.onmessage?.({ data: new TextEncoder().encode('> ').buffer });
    });
    expect(terminal.options.disableStdin).toBe(false);
    expect(terminal.written).toEqual(['> ']);
    expect(mounted!.host.textContent).toContain('You type here');
    expect(mounted!.host.querySelector('[data-testid="agent-session-terminal-readonly"]')).toBeNull();

    terminal.dataListener!('ls\r');
    terminal.binaryListener!('\x1b[M');
    terminal.resizeListener!({ cols: 100, rows: 30 });
    expect(new TextDecoder().decode(sockets[0].sent[0] as Uint8Array)).toBe('ls\r');
    expect(Array.from(sockets[0].sent[1] as Uint8Array)).toEqual([0x1b, 0x5b, 0x4d]);
    expect(sockets[0].sent[2]).toBe('{"type":"resize","cols":100,"rows":30}');
  });

  it('is read only on a second tab, with "Take the keyboard here"', async () => {
    await mountPanel();
    await serve((socket) => {
      socket.readyState = 1;
      socket.onopen?.({});
      socket.onmessage?.({ data: '{"type":"status","state":"taken_over","writer":false,"holder":"user-1"}' });
    });
    expect(terminals[0].options.disableStdin).toBe(true);
    const banner = mounted!.host.querySelector('[data-testid="agent-session-terminal-readonly"]');
    expect(banner?.textContent).toContain('Read only: another tab has the keyboard.');
    await mounted!.click(mounted!.host.querySelector('[data-testid="agent-session-take-keyboard"]'));
    expect(sockets[0].sent).toEqual(['{"type":"take_keyboard"}']);
    await serve((socket) => socket.onmessage?.({ data: '{"type":"status","state":"taken_over","writer":true,"holder":"user-1"}' }));
    expect(mounted!.host.querySelector('[data-testid="agent-session-terminal-readonly"]')).toBeNull();
    expect(terminals[0].options.disableStdin).toBe(false);
  });

  it('says why the terminal ended, and tells the page', async () => {
    const onEnded = await mountPanel();
    await serve((socket) => {
      socket.readyState = 1;
      socket.onopen?.({});
      socket.onmessage?.({ data: '{"type":"ended","reason":"tui_exit"}' });
      socket.onclose?.({ code: 1000, reason: '' });
    });
    const ended = mounted!.host.querySelector('[data-testid="agent-session-terminal-ended"]');
    expect(ended?.getAttribute('data-reason')).toBe('tui_exit');
    expect(ended?.textContent).toContain('The terminal program exited.');
    expect(onEnded).toHaveBeenCalledWith('tui_exit');
    expect(terminals[0].options.disableStdin).toBe(true);
  });

  it('says that the access ended on a 1008', async () => {
    await mountPanel();
    await serve((socket) => {
      socket.readyState = 1;
      socket.onopen?.({});
      socket.onclose?.({ code: 1008, reason: 'Your access to this terminal ended' });
    });
    expect(mounted!.host.textContent).toContain('Your access to this terminal ended.');
  });

  it('shows "Reconnecting…" after a drop and clears the screen for the new attach', async () => {
    await mountPanel();
    // After the mount: its flush waits on a real timer.
    vi.useFakeTimers();
    try {
      await serve((socket) => {
        socket.readyState = 1;
        socket.onopen?.({});
        socket.onmessage?.({ data: new TextEncoder().encode('old screen').buffer });
        socket.onclose?.({ code: 1006, reason: '' });
      });
      expect(mounted!.host.textContent).toContain('Reconnecting…');
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1000);
      });
      expect(sockets).toHaveLength(2);
      await serve((socket) => {
        socket.readyState = 1;
        socket.onopen?.({});
      });
      expect(terminals[0].resets).toBe(2);
      expect(terminals[0].written).toEqual([]);
      expect(mounted!.host.textContent).not.toContain('Reconnecting…');
    } finally {
      vi.useRealTimers();
    }
  });

  it('connects again from "Connect again" when the terminal failed and the session is still taken over', async () => {
    const onEnded = await mountPanel();
    await serve((socket) => {
      socket.readyState = 1;
      socket.onopen?.({});
      socket.onmessage?.({ data: '{"type":"ended","reason":"error"}' });
      socket.onclose?.({ code: 1000, reason: '' });
    });
    expect(onEnded).toHaveBeenCalledWith('error');
    const again = mounted!.host.querySelector('[data-testid="agent-session-terminal-connect-again"]');
    expect(again?.textContent).toContain('Connect again');

    await mounted!.click(again);
    await mounted!.flush();
    // A new terminal on a new socket; the old ones are gone.
    expect(terminals).toHaveLength(2);
    expect(terminals[0].disposed).toBe(true);
    expect(sockets).toHaveLength(2);
    expect(mounted!.host.querySelector('[data-testid="agent-session-terminal-ended"]')).toBeNull();
    expect(mounted!.host.textContent).toContain('Connecting…');
    await serve((socket) => {
      socket.readyState = 1;
      socket.onopen?.({});
      socket.onmessage?.({ data: '{"type":"status","state":"taken_over","writer":true,"holder":"user-1"}' });
    });
    expect(mounted!.host.textContent).toContain('You type here');
    expect(terminals[1].options.disableStdin).toBe(false);
  });

  it('offers "Connect again" after the tries were used, and not after an end the person chose', async () => {
    await mountPanel();
    await serve((socket) => {
      socket.readyState = 1;
      socket.onopen?.({});
      socket.onmessage?.({ data: '{"type":"ended","reason":"button"}' });
      socket.onclose?.({ code: 1000, reason: '' });
    });
    expect(mounted!.host.querySelector('[data-testid="agent-session-terminal-connect-again"]')).toBeNull();
  });

  it('says that the session moved on when it is not taken over any more', async () => {
    let taken = true;
    const onEnded = await mountPanel(vi.fn(), async () => taken);
    await serve((socket) => {
      socket.readyState = 1;
      socket.onopen?.({});
      socket.onclose?.({ code: 1000, reason: '' }); // no `ended`: no reason
    });
    expect(mounted!.host.querySelector('[data-testid="agent-session-terminal-ended"]')?.getAttribute('data-reason')).toBe('');
    taken = false;
    await mounted!.click(mounted!.host.querySelector('[data-testid="agent-session-terminal-connect-again"]'));
    await mounted!.flush();
    expect(sockets).toHaveLength(1);
    expect(onEnded).toHaveBeenLastCalledWith('not_taken_over');
    expect(mounted!.host.textContent).toContain('The session is not taken over any more.');
  });

  it('closes its socket and its terminal when it goes', async () => {
    await mountPanel();
    await mounted!.unmount();
    mounted = null;
    expect(sockets[0].closed).toBe(true);
    expect(terminals[0].disposed).toBe(true);
  });
});
