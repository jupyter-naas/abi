'use client';

/**
 * The terminal of a taken-over session: xterm.js on the terminal's WebSocket
 * (`lib/agent-sessions/terminal-socket.ts`). One tab is the writer; another tab of the
 * same person is read only, with a banner and "Take the keyboard here". After a short
 * network drop the panel connects again; when the terminal ends, it says why. When it ended
 * with no reason the person can act on (the tries were used, `error`, a close with no
 * reason) and the session is still taken over, "Connect again" opens a new terminal here.
 *
 * xterm.js loads in the browser only (`xterm-loader.ts`). No terminal byte is kept here.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Keyboard, RotateCw, SquareTerminal } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { formatter } from '@/i18n/format';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { getApiUrl } from '@/lib/config';
import {
  TerminalConnection,
  terminalEndLabel,
  terminalSocketUrl,
  type SocketLike,
  type TerminalConnectionState,
} from '@/lib/agent-sessions/terminal-socket';
import type { TerminalLease } from '@/lib/agent-sessions/types';
import { loadXterm, type FitLike, type TerminalLike } from './xterm-loader';
import '@xterm/xterm/css/xterm.css';

/** End reasons after which the terminal may still be there: the panel offers to connect again. */
const CONNECT_AGAIN = new Set(['lost', 'error', '']);

function sinceLabel(since: string): string | null {
  const at = Date.parse(since);
  if (Number.isNaN(at)) return null;
  return formatter().dateTime(new Date(at), { hour: 'numeric', minute: '2-digit' });
}

/** A string of `onBinary` (one byte for each character) as bytes. */
function binaryBytes(data: string): Uint8Array {
  const bytes = new Uint8Array(data.length);
  for (let i = 0; i < data.length; i += 1) bytes[i] = data.charCodeAt(i) & 0xff;
  return bytes;
}

export function TerminalPanel({
  sessionId,
  lease,
  stillTakenOver,
  onEnded,
  openSocket,
}: {
  sessionId: string;
  lease: TerminalLease | null;
  /** Before a retry: a read of the session (is it still taken over?). */
  stillTakenOver: () => Promise<boolean>;
  /** The terminal ended for this tab (the page reads the session again). */
  onEnded?: (reason: string) => void;
  /** A test gives a fake socket. */
  openSocket?: (url: string) => SocketLike;
}) {
  const t = useTranslations('agentSessions.terminal');
  const screen = useRef<HTMLDivElement>(null);
  const connection = useRef<TerminalConnection | null>(null);
  const terminal = useRef<TerminalLike | null>(null);
  const [state, setState] = useState<TerminalConnectionState>('connecting');
  const [writer, setWriter] = useState<boolean | null>(null);
  const [ended, setEnded] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  // Each "Connect again" makes a new terminal and a new connection.
  const [round, setRound] = useState(0);
  const [checking, setChecking] = useState(false);
  const checkRef = useRef(stillTakenOver);
  checkRef.current = stillTakenOver;
  const endedRef = useRef(onEnded);
  endedRef.current = onEnded;

  useEffect(() => {
    let disposed = false;
    let term: TerminalLike | null = null;
    let fit: FitLike | null = null;
    let observer: ResizeObserver | null = null;
    let conn: TerminalConnection | null = null;
    const encoder = new TextEncoder();
    const refit = () => {
      try {
        fit?.fit();
      } catch {
        // A hidden panel has no size: the next resize fits it.
      }
    };

    loadXterm().then(
      (xterm) => {
        if (disposed || !screen.current) return;
        term = xterm.createTerminal();
        fit = xterm.createFit();
        term.loadAddon(fit);
        term.options.disableStdin = true;
        term.open(screen.current);
        refit();
        terminal.current = term;
        const current = term;
        conn = new TerminalConnection({
          url: ({ cols, rows }) => terminalSocketUrl(getApiUrl(), sessionId, cols, rows, window.location.href),
          size: () => ({ cols: current.cols, rows: current.rows }),
          openSocket,
          stillTakenOver: () => checkRef.current(),
          onAttach: () => {
            current.reset();
            setNotice(null);
          },
          onBytes: (bytes) => current.write(bytes),
          onStatus: (status) => {
            setWriter(status.writer);
            current.options.disableStdin = !status.writer;
            if (status.writer) current.focus();
          },
          onError: (error) => setNotice(error.message || error.code),
          onState: setState,
          onEnded: (reason) => {
            current.options.disableStdin = true;
            setEnded(reason);
            endedRef.current?.(reason);
          },
        });
        connection.current = conn;
        current.onData((data) => conn?.send(encoder.encode(data)));
        current.onBinary((data) => conn?.send(binaryBytes(data)));
        current.onResize(({ cols, rows }) => conn?.resize(cols, rows));
        if (typeof ResizeObserver !== 'undefined') {
          observer = new ResizeObserver(refit);
          observer.observe(screen.current);
        }
        conn.start();
      },
      () => {
        if (!disposed) setFailed(true);
      },
    );

    return () => {
      disposed = true;
      observer?.disconnect();
      conn?.dispose();
      term?.dispose();
      connection.current = null;
      terminal.current = null;
    };
  }, [openSocket, sessionId, round]);

  const takeKeyboard = useCallback(() => connection.current?.takeKeyboard(), []);
  const connectAgain = useCallback(async () => {
    setChecking(true);
    let taken: boolean;
    try {
      taken = await checkRef.current();
    } catch {
      taken = true; // the read failed: the socket says
    } finally {
      setChecking(false);
    }
    if (!taken) {
      setEnded('not_taken_over');
      endedRef.current?.('not_taken_over');
      return;
    }
    setEnded(null);
    setWriter(null);
    setNotice(null);
    setState('connecting');
    setRound((value) => value + 1);
  }, []);
  const since = lease ? sinceLabel(lease.since) : null;
  const readOnly = writer === false && ended === null;

  return (
    <section className="agent-session-terminal" aria-label={t('title')} data-testid="agent-session-terminal" data-state={state}>
      <div className="agent-session-terminal-bar">
        <span className="agent-session-terminal-title">
          <SquareTerminal size={14} aria-hidden="true" />
          {t('title')}
        </span>
        {since && <span className="agent-session-terminal-lease">{t('since', { since })}</span>}
        {state === 'connecting' && (
          <Badge variant="info">
            <Spinner size={10} /> {' '}{t('connecting')}
          </Badge>
        )}
        {state === 'reconnecting' && (
          <Badge variant="warning" title={t('reconnectingHint')}>
            {t('reconnecting')}
          </Badge>
        )}
        {state === 'open' && writer === true && <Badge variant="success">{t('youType')}</Badge>}
      </div>
      {readOnly && (
        <div className="agent-session-terminal-readonly" data-testid="agent-session-terminal-readonly">
          <span>{t('readOnly')}</span>
          <Button size="sm" variant="secondary" onClick={takeKeyboard} data-testid="agent-session-take-keyboard">
            <Keyboard size={12} aria-hidden="true" />
            {t('takeKeyboard')}
          </Button>
        </div>
      )}
      {notice && (
        <Notice tone="error" className="agent-session-terminal-notice">
          {notice}
        </Notice>
      )}
      {ended !== null && (
        <div className="agent-session-terminal-ended" data-testid="agent-session-terminal-ended" data-reason={ended}>
          <Notice tone={ended === 'button' ? 'info' : 'warning'} className="agent-session-terminal-notice">
            {terminalEndLabel(ended)}
          </Notice>
          {CONNECT_AGAIN.has(ended) && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void connectAgain()}
              disabled={checking}
              data-testid="agent-session-terminal-connect-again"
            >
              <RotateCw size={12} aria-hidden="true" />
              {t('connectAgain')}
            </Button>
          )}
        </div>
      )}
      {failed && <Notice tone="error">{t('notLoaded')}</Notice>}
      <div className="agent-session-terminal-screen" ref={screen} data-read-only={readOnly ? '' : undefined} />
    </section>
  );
}
