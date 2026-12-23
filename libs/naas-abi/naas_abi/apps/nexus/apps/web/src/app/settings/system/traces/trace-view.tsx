'use client';

/** A whole trace: header, waterfall, and the selected span's detail. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, ExternalLink, Maximize2, Waypoints } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Ltr } from '@/components/ui/ltr';
import type { Failure } from '../data/data-api';
import { absoluteTime } from '../data/data-model';
import { Badge } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { Loading } from '@/components/ui/spinner';
import { RelativeTime } from '../data/data-ui';
import { CopyButton } from '@/components/ui/copy-button';
import type { TracesApi } from './traces-api';
import { buildRows, formatSpanMs, serviceColor } from './traces-model';
import type { Trace } from './traces-types';
import { SpanDetail } from './span-detail';
import { Waterfall } from './waterfall';

export function useTrace(api: TracesApi, traceId: string | null): { trace: Trace | null; failure: Failure | null } {
  const [trace, setTrace] = useState<Trace | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  useEffect(() => {
    setTrace(null);
    setFailure(null);
    if (!traceId) return;
    let cancelled = false;
    void api.trace(traceId).then((result) => {
      if (cancelled) return;
      if (result.ok) setTrace(result.data);
      else setFailure(result);
    });
    return () => {
      cancelled = true;
    };
  }, [api, traceId]);
  return { trace, failure };
}

export function TraceHeader({
  trace,
  uiUrl,
  onExpand,
}: {
  trace: Trace;
  uiUrl?: string | null;
  onExpand?: () => void;
}) {
  const t = useTranslations('settings.platform.system.traces');
  const tc = useTranslations('common');
  const root = useMemo(() => buildRows(trace)[0]?.span, [trace]);
  const errors = trace.services.reduce((n, s) => n + s.errors, 0);
  return (
    <header className="trace-header">
      <div className="trace-header-main">
        <h2 className="trace-title" title={root?.name}>
          {root ? (
            <>
              <bdi className="trace-title-service" style={{ color: serviceColor(root.service) }}>
                {root.service}
              </bdi>{' '}
              <Ltr>{root.name}</Ltr>
            </>
          ) : (
            tc('trace')
          )}
        </h2>
        <div className="trace-id">
          <code className="data-mono">{trace.trace_id}</code>
          <CopyButton value={trace.trace_id} label={t('copyTraceId')} />
        </div>
      </div>
      <dl className="trace-stats">
        <div>
          <dt>{t('started')}</dt>
          <dd title={absoluteTime(trace.start)}>
            <RelativeTime iso={trace.start} />
          </dd>
        </div>
        <div>
          <dt>{tc('duration')}</dt>
          <dd>{formatSpanMs(trace.duration_ms)}</dd>
        </div>
        <div>
          <dt>{t('spans')}</dt>
          <dd>{trace.spans.length}</dd>
        </div>
        <div>
          <dt>{t('errors')}</dt>
          <dd className={errors ? 'trace-stat-error' : undefined}>{errors}</dd>
        </div>
      </dl>
      <div className="trace-services">
        {trace.services.map((s) => (
          <span key={s.name} className="trace-service-chip">
            <span className="trace-service-dot" style={{ backgroundColor: serviceColor(s.name) }} aria-hidden="true" />
            {s.name}
            <span className="data-muted">{s.spans}</span>
            {s.errors > 0 && <Badge variant="destructive">{t('errCount', { count: s.errors })}</Badge>}
          </span>
        ))}
        <span className="data-spacer" />
        {onExpand && (
          <button type="button" className="data-text-button" onClick={onExpand}>
            <Maximize2 size={12} aria-hidden="true" /> {t('openInTraces')}
          </button>
        )}
        {uiUrl && (
          <a className="data-text-button" href={`${uiUrl.replace(/\/$/, '')}/trace/${trace.trace_id}`} target="_blank" rel="noopener noreferrer">
            {t('jaeger')} <ExternalLink size={11} aria-hidden="true" />
          </a>
        )}
      </div>
    </header>
  );
}

export function TraceView({
  api,
  traceId,
  compact = false,
  uiUrl,
  selectedSpan,
  onSelectSpan,
  onOpenTrace,
  onExpand,
}: {
  api: TracesApi;
  traceId: string;
  compact?: boolean;
  uiUrl?: string | null;
  selectedSpan?: string | null;
  onSelectSpan?: (spanId: string | null) => void;
  onOpenTrace?: (traceId: string) => void;
  onExpand?: () => void;
}) {
  const t = useTranslations('settings.platform.system.traces');
  const { trace, failure } = useTrace(api, traceId);
  const [localSpan, setLocalSpan] = useState<string | null>(null);
  const spanId = selectedSpan !== undefined ? selectedSpan : localSpan;
  const select = (id: string | null) => (onSelectSpan ? onSelectSpan(id) : setLocalSpan(id));
  const span = trace?.spans.find((s) => s.span_id === spanId) ?? null;
  const side = useRef<HTMLElement>(null);

  // Embedded, the detail opens below the waterfall: bring it into view.
  useEffect(() => {
    if (compact && span) side.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
  }, [compact, span?.span_id]); // eslint-disable-line react-hooks/exhaustive-deps

  if (failure) {
    return (
      <EmptyState
        icon={failure.status === 404 ? <Waypoints size={22} strokeWidth={1.5} /> : <AlertTriangle size={22} strokeWidth={1.5} />}
        title={failure.status === 404 ? t('notFound') : t('loadFailed')}
        description={
          failure.status === 404
            ? t('notFoundDescription')
            : failure.reason
        }
      />
    );
  }
  if (!trace) return <Loading />;

  return (
    <div className={compact ? 'trace-view trace-view-compact' : 'trace-view'}>
      <TraceHeader trace={trace} uiUrl={uiUrl} onExpand={onExpand} />
      <div className="trace-body">
        <div className="trace-main">
          <Waterfall trace={trace} selected={spanId} onSelect={(id) => select(id === spanId ? null : id)} />
        </div>
        {span && (
          <aside ref={side} className="trace-side" aria-label={t('selectedSpan')}>
            <SpanDetail span={span} trace={trace} onSelect={select} onOpenTrace={onOpenTrace} onClose={() => select(null)} />
          </aside>
        )}
      </div>
    </div>
  );
}
