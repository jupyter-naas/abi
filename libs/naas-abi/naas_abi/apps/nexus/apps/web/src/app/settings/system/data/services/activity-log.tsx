'use client';

import './activity-log.css';

import { ArrowLeftRight, CircleUser, Cpu, Globe, ScrollText, UserRound, type LucideIcon } from 'lucide-react';
import { dayLabel, parseJson } from '../data-model';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import { Badge } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { RelativeTime, type Tone } from '../data-ui';
import { CopyButton } from '@/components/ui/copy-button';
import { JsonTree } from '../viewers/json-tree';
import { LogTime } from './event';
import { useFormatter, useTranslations } from 'next-intl';
import { msg, type Text } from '@/i18n/message';
import { dm, noun, Say } from '../data-text';
import type { ServiceView } from './types';

const KIND_ICONS: Record<string, LucideIcon> = {
  user: UserRound,
  service: Cpu,
  anonymous: Globe,
};

const KIND_TONES: Record<string, Tone> = { user: 'primary', service: 'info', anonymous: 'neutral' };

const SLOW_MS = 1000;

export function MethodPill({ method }: { method: string | undefined }) {
  if (!method) return null;
  const m = method.toUpperCase();
  return <span className={`data-activity-log-method data-activity-log-method-${m.toLowerCase()}`}>{m}</span>;
}

export function statusClass(status: string | number | undefined): string {
  const code = Number(status);
  if (!code) return 'unknown';
  if (code >= 500) return '5xx';
  if (code >= 400) return '4xx';
  if (code >= 300) return '3xx';
  return '2xx';
}

export function StatusCode({ status }: { status: string | number | undefined }) {
  if (status === undefined || status === '') return null;
  return <span className={`data-activity-log-status data-activity-log-status-${statusClass(status)}`}>{status}</span>;
}

function Duration({ ms }: { ms: string | number | undefined }) {
  const format = useFormatter();
  if (ms === undefined || ms === '') return <span className="data-muted">—</span>;
  const value = Number(ms);
  const shown =
    value >= SLOW_MS
      ? format.number(value / 1000, { style: 'unit', unit: 'second', unitDisplay: 'short', maximumFractionDigits: value >= 10_000 ? 0 : 1 })
      : format.number(value, { style: 'unit', unit: 'millisecond', unitDisplay: 'short' });
  return <span className={value >= SLOW_MS ? 'data-num data-activity-log-slow' : 'data-num'}>{shown}</span>;
}

interface ActivityDocument {
  actor_id?: string;
  seq?: number;
  event_type?: string;
  timestamp?: string;
  correlation_id?: string | null;
  attributes?: Record<string, unknown>;
}

function documentOf(detail: ResourceDetail): ActivityDocument | undefined {
  const view = detail.view as { type?: string; value?: unknown } | null | undefined;
  if (view?.type === 'json' && view.value && typeof view.value === 'object') return view.value as ActivityDocument;
  return parseJson(detail.content?.text) as ActivityDocument | undefined;
}

const SHOWN = new Set([
  'method',
  'path',
  'status_code',
  'duration_ms',
  'ip',
  'user_agent',
  'query_params',
  'request_body',
  'request_body_size',
  'request_body_truncated',
  'has_auth_header',
  'content_type',
  'error',
]);

/** "[PATH_SKIPPED]" or "[MULTIPART:1234]": why the middleware kept no body. */
function skippedBody(body: unknown): Text | null {
  if (typeof body !== 'string') return null;
  const match = body.match(/^\[([A-Z_]+)(?::(\d+))?\]$/);
  if (!match) return null;
  const known = ['PATH_SKIPPED', 'MULTIPART', 'DISABLED'].includes(match[1]);
  return dm('services.activityLog.skipped', {
    why: known ? match[1] : 'other',
    // The middleware's own marker, as it wrote it, when we do not know it.
    marker: match[1].toLowerCase().replace(/_/g, ' '),
    size: match[2] ?? '',
    hasSize: match[2] ? 'true' : 'false',
  });
}

export function RequestPreview({ detail }: { detail: ResourceDetail }) {
  const t = useTranslations('settings.platform.system.data.services.activityLog');
  const tc = useTranslations('common');
  const doc = documentOf(detail);
  if (!doc) return <EmptyState icon={<ScrollText size={22} strokeWidth={1.5} />} title={t('nothingRecorded')} />;
  const a = doc.attributes ?? {};
  if (!a.method && !a.path) {
    return (
      <div className="data-activity-log-preview">
        <p className="data-activity-log-type">{doc.event_type}</p>
        <JsonTree value={a} />
      </div>
    );
  }
  const query = a.query_params && typeof a.query_params === 'object' ? (a.query_params as Record<string, string>) : null;
  const queryString = query ? `?${new URLSearchParams(query).toString()}` : '';
  const skipped = skippedBody(a.request_body);
  const rest = Object.fromEntries(Object.entries(a).filter(([k]) => !SHOWN.has(k)));
  return (
    <div className="data-activity-log-preview">
      <div className="data-activity-log-request">
        <div className="data-activity-log-request-line">
          <MethodPill method={String(a.method ?? '')} />
          <code className="data-activity-log-path">
            {String(a.path ?? '')}
            <span className="data-activity-log-query">{queryString}</span>
          </code>
          <CopyButton value={`${a.path ?? ''}${queryString}`} label={t('copyPath')} />
        </div>
        <dl className="data-activity-log-stats">
          <div>
            <dt>{tc('status')}</dt>
            <dd>
              <StatusCode status={a.status_code as number | undefined} />
            </dd>
          </div>
          <div>
            <dt>{tc('duration')}</dt>
            <dd>
              <Duration ms={a.duration_ms as number | undefined} />
            </dd>
          </div>
          <div>
            <dt>{t('at')}</dt>
            <dd>
              <RelativeTime iso={doc.timestamp} />
            </dd>
          </div>
          <div>
            <dt>{t('client')}</dt>
            <dd className="data-mono">{String(a.ip ?? '—')}</dd>
          </div>
          <div>
            <dt>{t('signedIn')}</dt>
            <dd>{a.has_auth_header ? <Badge variant="success">{t('yes')}</Badge> : <Badge>{t('no')}</Badge>}</dd>
          </div>
        </dl>
        {typeof a.error === 'string' && <Notice tone="error">{t('raised', { error: a.error })}</Notice>}
        {a.user_agent ? <p className="data-activity-log-agent">{String(a.user_agent)}</p> : null}
        {doc.correlation_id && (
          <p className="data-activity-log-correlation">
            <span className="data-muted">{t('correlation')}</span>
            <code className="data-mono">{doc.correlation_id}</code>
            <CopyButton value={doc.correlation_id} label={t('copyCorrelation')} />
          </p>
        )}
      </div>
      {query && (
        <section className="data-section">
          <h4 className="data-section-title">{t('queryParameters')}</h4>
          <table className="data-kv">
            <tbody>
              {Object.entries(query).map(([k, v]) => (
                <tr key={k}>
                  <th>{k}</th>
                  <td className="data-mono">{v}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {a.request_body !== undefined && (
        <section className="data-section">
          <h4 className="data-section-title">
            {t('requestBody')}
            {typeof a.content_type === 'string' && <span className="data-activity-log-ctype">{a.content_type}</span>}
          </h4>
          {skipped ? (
            <Notice tone="info">
              <Say text={skipped} />
            </Notice>
          ) : typeof a.request_body === 'string' ? (
            <pre className="data-text">{a.request_body}</pre>
          ) : (
            <JsonTree value={a.request_body} />
          )}
          {a.request_body_truncated ? <p className="data-muted">{t('truncated')}</p> : null}
        </section>
      )}
      {Object.keys(rest).length > 0 && (
        <section className="data-section">
          <h4 className="data-section-title">{t('otherAttributes')}</h4>
          <JsonTree value={rest} />
        </section>
      )}
    </div>
  );
}

function actorIcon(entry: ResourceEntry): LucideIcon {
  if (entry.kind === 'item') return entry.attributes.method ? ArrowLeftRight : ScrollText;
  return KIND_ICONS[entry.attributes.kind ?? ''] ?? CircleUser;
}

export const activityLogView: ServiceView = {
  name: 'activity_log',
  label: dm('services.activityLog.label'),
  description: dm('services.activityLog.description'),
  icon: ScrollText,
  readOnly: true,
  noun: noun('event'),
  nounFor: (entry) => (entry.kind === 'container' ? noun('actor') : noun('request')),
  entryIcon: actorIcon,
  level: (depth) =>
    depth === 0
      ? {
          noun: noun('actor'),
          columns: [
            {
              id: 'kind',
              label: dm('columns.kind'),
              width: '96px',
              render: (e) =>
                e.attributes.kind ? <Badge variant={KIND_TONES[e.attributes.kind] ?? 'neutral'}>{e.attributes.kind}</Badge> : null,
            },
            { id: 'last', label: dm('services.activityLog.lastActive'), width: '104px', render: (e) => <RelativeTime iso={e.modified} /> },
          ],
          emptyTitle: dm('services.activityLog.actorsEmptyTitle'),
          emptyText: dm('services.activityLog.actorsEmptyText'),
        }
      : {
          noun: noun('request'),
          columns: [
            { id: 'method', label: dm('services.activityLog.method'), width: '64px', render: (e) => <MethodPill method={e.attributes.method} /> },
            { id: 'status', label: msg('common.status'), width: '48px', render: (e) => <StatusCode status={e.attributes.status} /> },
            {
              id: 'duration',
              label: dm('services.activityLog.took'),
              width: '64px',
              align: 'end',
              render: (e) => <Duration ms={e.attributes.duration_ms} />,
            },
            { id: 'when', label: dm('services.activityLog.when'), width: '96px', render: (e) => <LogTime iso={e.modified} /> },
          ],
          groupBy: (e) => dayLabel(e.modified),
          emptyTitle: dm('services.activityLog.requestsEmptyTitle'),
          emptyText: dm('services.activityLog.requestsEmptyText'),
        },
  facts: (detail) => {
    const a = detail.entry.attributes;
    if (detail.entry.kind === 'container') return [];
    return [
      ...(a.method ? [{ label: dm('services.activityLog.method'), value: <MethodPill method={a.method} /> }] : []),
      ...(a.status ? [{ label: msg('common.status'), value: <StatusCode status={a.status} /> }] : []),
      ...(a.duration_ms ? [{ label: dm('services.activityLog.took'), value: <Duration ms={a.duration_ms} /> }] : []),
      { label: dm('services.activityLog.at'), value: <RelativeTime iso={detail.entry.modified} /> },
    ];
  },
  preview: (detail) => (detail.entry.kind === 'item' ? <RequestPreview detail={detail} /> : null),
};
