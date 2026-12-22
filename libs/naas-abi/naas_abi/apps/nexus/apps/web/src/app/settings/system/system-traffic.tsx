'use client';

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import { msg, UserError, useText, type Text } from '@/i18n/message';
import { Pause, Play, Square, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { EmptyState } from '@/components/ui/empty-state';
import { Select } from '@/components/ui/input';
import { SearchBox } from '@/components/ui/search-box';
import { Toolbar, ToolbarGroup, ToolbarSeparator } from '@/components/ui/toolbar';
import { settingsTable } from '@/components/settings/settings-ui';
import { cn } from '@/lib/utils';
import { formatBytes, formatMs } from './system-format';
import type { Tone } from './system-model';
import {
  appendTraffic,
  filterTraffic,
  liveSourceLabel,
  summarizeTraffic,
  traceLink,
  tracesLinkable,
  type TrafficEvent,
  type TrafficFilters,
} from './system-traffic-model';
import { loadSystem } from './system-api';
import { streamTraffic } from './system-traffic-stream';
import type { TelemetryInfo } from './system-types';
import { SourceNote, Status } from './system-ui';
import { systemTracePath } from './system-tabs';

const KINDS = ['all', 'service', 'transfer', 'model', 'discovery', 'agent', 'job', 'event'];

function statusTone(status: string): Tone {
  if (status === 'ok') return 'ok';
  if (status === 'published') return 'muted';
  if (status === 'no_reply') return 'warn';
  return 'error';
}

function clock(at: number, format: ReturnType<typeof useFormatter>): string {
  return format.dateTime(new Date(at * 1000), {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    fractionalSecondDigits: 3,
    hourCycle: 'h23',
  });
}

function TraceCell({
  traceId,
  tracing,
  onOpen,
}: {
  traceId: string;
  tracing: boolean;
  onOpen?: (traceId: string) => void;
}) {
  if (!traceId) return <>–</>;
  const href = traceLink(tracing, traceId);
  if (!href) return <>{traceId.slice(0, 8)}</>;
  return (
    <a
      className="system-link"
      data-trace
      href={href}
      onClick={(event) => {
        // The link, not its row, handles the click (a modified click opens a new tab).
        event.stopPropagation();
        if (!onOpen || event.metaKey || event.ctrlKey) return;
        event.preventDefault();
        onOpen(traceId);
      }}
    >
      {traceId.slice(0, 8)}
    </a>
  );
}

/** A section of the Live pane: a title line, then its table. */
function LiveSection({ title, description, children }: { title: string; description: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2" aria-label={title}>
      <div>
        <h3 className="text-sm font-medium text-foreground">{title}</h3>
        <p className="text-xs text-muted-foreground">{description}</p>
      </div>
      {children}
    </section>
  );
}

/**
 * Filters, per-service summary and the recent calls (presentational). `controls` and
 * `status` (the stream's) share the filters' toolbar. A row with a trace opens it when
 * tracing is on (`onOpenTrace`).
 */
export function TrafficView({
  events,
  filters,
  onFilters,
  tracing = false,
  onOpenTrace,
  controls,
  status,
  children,
}: {
  events: TrafficEvent[];
  filters: TrafficFilters;
  onFilters: (filters: TrafficFilters) => void;
  tracing?: boolean;
  onOpenTrace?: (traceId: string) => void;
  controls?: ReactNode;
  status?: ReactNode;
  /** Shown above the tables (the footnote, a stream failure). */
  children?: ReactNode;
}) {
  const t = useTranslations('settings.platform.system.traffic');
  const tc = useTranslations('common');
  const format = useFormatter();
  const shown = filterTraffic(events, filters);
  const summary = summarizeTraffic(shown);
  const opens = (traceId: string) => Boolean(onOpenTrace && traceLink(tracing, traceId));

  return (
    <>
      <Toolbar label={t('toolbar')} end={status}>
        {controls ? (
          <>
            <ToolbarGroup>{controls}</ToolbarGroup>
            <ToolbarSeparator />
          </>
        ) : null}
        <ToolbarGroup className="flex-1">
          <Select
            className="h-8 w-auto text-xs"
            value={filters.kind}
            aria-label={t('kind')}
            onChange={(e) => onFilters({ ...filters, kind: e.target.value })}
          >
            {KINDS.map((kind) => (
              <option key={kind} value={kind}>{kind === 'all' ? t('allKinds') : kind}</option>
            ))}
          </Select>
          <SearchBox
            className="flex-1"
            placeholder={t('filterPlaceholder')}
            value={filters.text}
            onChange={(text) => onFilters({ ...filters, text })}
          />
          <Checkbox
            label={t('errorsOnly')}
            checked={filters.errorsOnly}
            onCheckedChange={(errorsOnly) => onFilters({ ...filters, errorsOnly })}
          />
        </ToolbarGroup>
      </Toolbar>

      <div className="flex flex-col gap-6 p-6">
        {children}
        <LiveSection title={t('byService')} description={t('callsInView', { count: shown.length })}>
          {summary.length === 0 ? (
            <EmptyState framed title={t('nothingYet')} description={t('nothingYetDescription')} />
          ) : (
            <div className={settingsTable.wrapper}>
              <table className={settingsTable.table}>
                <thead>
                  <tr className={settingsTable.headRow}>
                    <th className={settingsTable.th}>{t('kind')}</th>
                    <th className={settingsTable.th}>{t('serviceMethod')}</th>
                    <th className={cn(settingsTable.th, 'text-right')}>{t('calls')}</th>
                    <th className={cn(settingsTable.th, 'text-right')}>{t('errors')}</th>
                    <th className={cn(settingsTable.th, 'text-right')}>{t('avgLatency')}</th>
                    <th className={cn(settingsTable.th, 'text-right')}>{t('bytes')}</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.map((row) => (
                    <tr key={row.key} className={settingsTable.row} data-traffic-summary={row.key}>
                      <td className={settingsTable.td}>{row.kind}</td>
                      <td className={cn(settingsTable.td, 'font-mono text-xs')}>{row.service}.{row.method}</td>
                      <td className={cn(settingsTable.td, 'text-right tabular-nums')}>{row.calls}</td>
                      <td className={cn(settingsTable.td, 'text-right tabular-nums')}>{row.errors}</td>
                      <td className={cn(settingsTable.td, 'text-right tabular-nums')}>{formatMs(row.averageMs)}</td>
                      <td className={cn(settingsTable.td, 'text-right tabular-nums')}>{formatBytes(row.bytes)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </LiveSection>

        <LiveSection title={t('recentCalls')} description={t('recentCallsDescription')}>
          {shown.length === 0 ? (
            <EmptyState framed title={t('noCalls')} description={t('noCallsDescription')} />
          ) : (
            <div className={settingsTable.wrapper}>
              <table className={settingsTable.table}>
                <thead>
                  <tr className={settingsTable.headRow}>
                    <th className={settingsTable.th}>{tc('time')}</th>
                    <th className={settingsTable.th}>{t('kind')}</th>
                    <th className={settingsTable.th}>{t('serviceMethod')}</th>
                    <th className={settingsTable.th}>{t('caller')}</th>
                    <th className={cn(settingsTable.th, 'text-right')}>{t('request')}</th>
                    <th className={cn(settingsTable.th, 'text-right')}>{t('reply')}</th>
                    <th className={cn(settingsTable.th, 'text-right')}>{t('latency')}</th>
                    <th className={settingsTable.th}>{tc('status')}</th>
                    <th className={settingsTable.th}>{tc('trace')}</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((e, index) => (
                    <tr
                      key={`${e.at}-${e.subject}-${index}`}
                      className={cn(settingsTable.row, opens(e.trace_id) && 'cursor-pointer')}
                      data-traffic-row
                      onClick={opens(e.trace_id) ? () => onOpenTrace?.(e.trace_id) : undefined}
                    >
                      <td className={cn(settingsTable.td, 'font-mono text-xs')}>{clock(e.at, format)}</td>
                      <td className={settingsTable.td}>{e.kind}</td>
                      <td className={cn(settingsTable.td, 'font-mono text-xs')} title={e.subject}>{e.service}.{e.method}</td>
                      <td className={cn(settingsTable.td, e.caller ? 'font-mono text-xs' : 'text-muted-foreground')}>{e.caller || '–'}</td>
                      <td className={cn(settingsTable.td, 'text-right tabular-nums')}>{formatBytes(e.request_bytes)}</td>
                      <td className={cn(settingsTable.td, 'text-right tabular-nums')}>{e.reply_bytes === null ? '–' : formatBytes(e.reply_bytes)}</td>
                      <td className={cn(settingsTable.td, 'text-right tabular-nums')}>{e.latency_ms === null ? '–' : formatMs(e.latency_ms)}</td>
                      <td className={settingsTable.td}>
                        <Status tone={statusTone(e.status)} label={e.error_code ? `${e.status} ${e.error_code}` : e.status} />
                      </td>
                      <td className={cn(settingsTable.td, 'font-mono text-xs')} title={e.trace_id || undefined}>
                        <TraceCell traceId={e.trace_id} tracing={tracing} onOpen={onOpenTrace} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </LiveSection>
      </div>
    </>
  );
}

type StreamState =
  | { state: 'idle' }
  | { state: 'connecting' }
  | { state: 'live'; label: Text }
  | { state: 'stopped' }
  | { state: 'ended'; reason: Text }
  | { state: 'unavailable'; source?: string; reason: Text };

/**
 * Live NATS traffic, the Live mode of Traces: runs a tap on the API only while it streams,
 * and stops it when the mode is left (unmount). `onOpenTrace`: where a call's trace opens
 * (Traces' Search mode by default).
 */
export function SystemTraffic({ onOpenTrace }: { onOpenTrace?: (traceId: string) => void } = {}) {
  const router = useRouter();
  const t = useTranslations('settings.platform.system.traffic');
  const tCommon = useTranslations('common');
  const text = useText();
  const [stream, setStream] = useState<StreamState>({ state: 'idle' });
  const [events, setEvents] = useState<TrafficEvent[]>([]);
  const [dropped, setDropped] = useState(0);
  const [paused, setPaused] = useState(false);
  const [filters, setFilters] = useState<TrafficFilters>({ kind: 'all', text: '', errorsOnly: false });
  const [tracing, setTracing] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const pausedRef = useRef(false);
  pausedRef.current = paused;

  const stop = useCallback(() => {
    controller.current?.abort();
    controller.current = null;
  }, []);

  const start = useCallback(() => {
    stop();
    const abort = new AbortController();
    controller.current = abort;
    setStream({ state: 'connecting' });
    streamTraffic({
      signal: abort.signal,
      onFrame: (frame) => {
        if (frame.type === 'status') {
          if (frame.state === 'live') setStream({ state: 'live', label: liveSourceLabel(frame.source, frame.skipped) });
          else if (frame.state === 'unavailable') setStream({ state: 'unavailable', source: frame.source ?? undefined, reason: frame.reason ?? '' });
          else setStream({ state: 'ended', reason: frame.reason ?? msg('settings.platform.system.traffic.streamEnded') });
          return;
        }
        setDropped(frame.dropped);
        if (!pausedRef.current) setEvents((list) => appendTraffic(list, frame.events));
      },
    })
      .then(() => {
        setStream((s) => (s.state === 'live' || s.state === 'connecting' ? { state: 'ended', reason: msg('settings.platform.system.traffic.streamEnded') } : s));
      })
      .catch((error: unknown) => {
        if (abort.signal.aborted) {
          setStream({ state: 'stopped' });
          return;
        }
        setStream({
          state: 'unavailable',
          reason: error instanceof UserError ? error.text : error instanceof Error ? error.message : String(error),
        });
      });
  }, [stop]);

  useEffect(() => stop, [stop]);

  useEffect(() => {
    let cancelled = false;
    loadSystem<TelemetryInfo>('/telemetry').then((loaded) => {
      if (!cancelled && loaded.ok) setTracing(tracesLinkable(loaded.data));
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const running = stream.state === 'live' || stream.state === 'connecting';

  return (
    <TrafficView
      events={events}
      filters={filters}
      onFilters={setFilters}
      tracing={tracing}
      onOpenTrace={onOpenTrace ?? ((traceId) => router.push(systemTracePath(traceId)))}
      controls={
        <>
          {running ? (
            <Button variant="secondary" size="sm" onClick={stop}>
              <Square size={14} aria-hidden="true" />
              {t('stop')}
            </Button>
          ) : (
            <Button size="sm" onClick={start}>
              <Play size={14} aria-hidden="true" />
              {t('start')}
            </Button>
          )}
          <Button variant="secondary" size="sm" disabled={!running} onClick={() => setPaused((p) => !p)}>
            <Pause size={14} aria-hidden="true" />
            {paused ? t('resume') : t('pause')}
          </Button>
          <Button variant="secondary" size="sm" onClick={() => setEvents([])}>
            <Trash2 size={14} aria-hidden="true" />
            {tCommon('clear')}
          </Button>
        </>
      }
      status={
        <span className="system-traffic-state">
          {stream.state === 'live' && <Status tone="ok" label={paused ? t('paused', { label: text(stream.label) }) : text(stream.label)} />}
          {stream.state === 'connecting' && <Status tone="warn" label={t('connecting')} />}
          {stream.state === 'stopped' && <Status tone="muted" label={t('stopped')} />}
          {stream.state === 'ended' && <Status tone="muted" label={t('ended', { reason: text(stream.reason) })} />}
          {dropped > 0 && <span className="system-traffic-dropped">{t('dropped', { count: dropped })}</span>}
        </span>
      }
    >
      <p className="system-footnote">
        {t('footnote')}
      </p>
      {stream.state === 'unavailable' && <SourceNote label={t('toolbar')} reason={text(stream.reason)} />}
    </TrafficView>
  );
}
