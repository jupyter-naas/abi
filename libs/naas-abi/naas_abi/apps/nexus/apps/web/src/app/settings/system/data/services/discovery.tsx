'use client';

import './discovery.css';

import { Boxes, Hourglass, Radar, Server } from 'lucide-react';
import { formatDuration, parseJson } from '../data-model';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import { Badge } from '@/components/ui/badge';
import { StatusPill, useNow, type Tone } from '../data-ui';
import { JsonTree } from '../viewers/json-tree';
import { StatusView, phaseTone } from '../viewers/status-view';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { dm, navLabel, noun } from '../data-text';
import type { ServiceView } from './types';

const WARN_SECONDS = 60;

/** Seconds until ``iso`` (negative once past). */
export function secondsLeft(iso: string | undefined, now: number): number | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  return Number.isNaN(at) ? null : Math.round((at - now) / 1000);
}

export function leaseTone(seconds: number | null): Tone {
  if (seconds === null) return 'neutral';
  if (seconds <= 0) return 'destructive';
  if (seconds <= WARN_SECONDS) return 'warning';
  return 'success';
}

export function leaseLabel(seconds: number | null): Text {
  if (seconds === null) return '—';
  if (seconds <= 0) return dm('services.discovery.leaseExpired', { duration: formatDuration(-seconds) });
  return dm('services.discovery.leaseRenews', { duration: formatDuration(seconds) });
}

/** The lease expiry, ticking every second: green, amber near expiry, red once expired. */
export function LeaseCountdown({ iso }: { iso: string | undefined }) {
  const text = useText();
  const now = useNow(1000);
  const seconds = secondsLeft(iso, now);
  return (
    <span className={`data-discovery-lease data-discovery-lease-${leaseTone(seconds)}`} title={iso}>
      <Hourglass size={12} aria-hidden="true" />
      {text(leaseLabel(seconds))}
    </span>
  );
}

/** ``"READY 2, STARTING 1"`` as (status, count) pairs. */
export function statusMix(value: string | undefined): [string, number][] {
  return (value ?? '')
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => {
      const cut = part.lastIndexOf(' ');
      return [part.slice(0, cut), Number(part.slice(cut + 1)) || 0] as [string, number];
    });
}

function list(value: string | undefined): string[] {
  return (value ?? '')
    .split(',')
    .map((v) => v.trim())
    .filter(Boolean);
}

function Chips({ values, tone = 'neutral', max = 6 }: { values: string[]; tone?: Tone; max?: number }) {
  if (!values.length) return null;
  return (
    <span className="data-discovery-chips">
      {values.slice(0, max).map((v) => (
        <Badge key={v} variant={tone}>
          {v}
        </Badge>
      ))}
      {values.length > max && <Badge>+{values.length - max}</Badge>}
    </span>
  );
}

function ModuleCard({ entry }: { entry: ResourceEntry }) {
  const t = useTranslations('settings.platform.system.data.services.discovery');
  const tc = useTranslations('common');
  const a = entry.attributes;
  return (
    <div className="data-discovery-card">
      <span className="data-discovery-pills">
        {statusMix(a.status).map(([status, count]) => (
          <StatusPill key={status} tone={phaseTone(status)} label={t('statusCount', { count, status: status.toLowerCase() })} />
        ))}
      </span>
      {list(a.agents).length > 0 && (
        <span className="data-discovery-row">
          <span className="data-discovery-label">{tc('agents')}</span>
          <Chips values={list(a.agents)} tone="info" />
        </span>
      )}
      {list(a.jobs).length > 0 && (
        <span className="data-discovery-row">
          <span className="data-discovery-label">{t('jobs')}</span>
          <Chips values={list(a.jobs)} />
        </span>
      )}
    </div>
  );
}

interface Job {
  name: string;
  description?: string;
  triggers?: string[];
  max_concurrency?: number;
  max_attempts?: number;
  timeout_seconds?: number | null;
}

interface Agent {
  name: string;
  description?: string;
  capabilities?: string[];
}

function DiscoveryPreview({ detail }: { detail: ResourceDetail }) {
  const t = useTranslations('settings.platform.system.data.services.discovery');
  const view = (detail.view ?? {}) as {
    phase?: string;
    fields?: Record<string, unknown>;
    lease_expires_at?: string;
    agents?: Agent[];
    jobs?: Job[];
    dependencies?: { module_id: string; contract_major: number }[];
  };
  const descriptor = parseJson(detail.content?.text);
  const fields = { ...(view.fields ?? {}) };
  delete fields['Lease expires'];
  return (
    <div className="data-discovery-preview">
      <div className="data-discovery-head">
        {view.phase && <StatusPill tone={phaseTone(view.phase)} label={view.phase} />}
        <LeaseCountdown iso={view.lease_expires_at ?? detail.entry.attributes.lease_expires_at} />
      </div>
      <StatusView fields={fields} />
      <section className="data-section">
        <h4 className="data-section-title">{t('agentsCount', { count: view.agents?.length ?? 0 })}</h4>
        {view.agents?.length ? (
          <div className="data-discovery-agents">
            {view.agents.map((agent) => (
              <div key={agent.name} className="data-discovery-agent">
                <p className="data-discovery-agent-name">{agent.name}</p>
                {agent.description && <p dir="auto" className="data-discovery-agent-text own-direction">{agent.description}</p>}
                <Chips values={agent.capabilities ?? []} max={4} />
              </div>
            ))}
          </div>
        ) : (
          <p className="data-muted">{t('noAgent')}</p>
        )}
      </section>
      <section className="data-section">
        <h4 className="data-section-title">{t('jobsCount', { count: view.jobs?.length ?? 0 })}</h4>
        {view.jobs?.length ? (
          <table className="data-kv data-discovery-jobs">
            <tbody>
              {view.jobs.map((job) => (
                <tr key={job.name}>
                  <th>{job.name}</th>
                  <td>
                    <Chips values={job.triggers ?? []} />
                    <span className="data-muted">
                      {[
                        job.max_concurrency ? t('concurrent', { count: job.max_concurrency }) : '',
                        job.max_attempts ? t('attempts', { count: job.max_attempts }) : '',
                        job.timeout_seconds ? t('timeout', { duration: formatDuration(job.timeout_seconds) }) : '',
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="data-muted">{t('noJob')}</p>
        )}
      </section>
      {view.dependencies && view.dependencies.length > 0 && (
        <section className="data-section">
          <h4 className="data-section-title">{t('dependsOn')}</h4>
          <Chips values={view.dependencies.map((d) => `${d.module_id} v${d.contract_major}`)} max={20} />
        </section>
      )}
      {descriptor !== undefined && (
        <section className="data-section">
          <h4 className="data-section-title">{t('descriptor')}</h4>
          <JsonTree value={descriptor} depth={1} />
        </section>
      )}
    </div>
  );
}

export const discoveryView: ServiceView = {
  name: 'discovery',
  label: navLabel('discovery'),
  description: dm('services.discovery.description'),
  icon: Radar,
  noun: noun('instance'),
  entryIcon: (entry) => (entry.kind === 'container' ? Boxes : Server),
  nounFor: (entry) => (entry.kind === 'container' ? noun('module') : noun('instance')),
  deleteVerb: 'evict',
  level: (depth) =>
    depth === 0
      ? {
          noun: noun('module'),
          layout: 'cards',
          card: (entry) => <ModuleCard entry={entry} />,
          columns: [
            {
              id: 'instances',
              label: dm('services.discovery.instances'),
              width: '80px',
              render: (e) => <span className="data-num">{e.attributes.instances ?? '—'}</span>,
            },
            { id: 'lease', label: dm('services.discovery.lease'), width: '160px', render: (e) => <LeaseCountdown iso={e.attributes.lease_expires_at} /> },
            {
              id: 'versions',
              label: dm('services.discovery.version'),
              width: '100px',
              render: (e) => <span className="data-mono">{e.attributes.versions || '—'}</span>,
            },
          ],
          emptyTitle: dm('services.discovery.modulesEmptyTitle'),
          emptyText: dm('services.discovery.modulesEmptyText'),
        }
      : {
          noun: noun('instance'),
          columns: [
            {
              id: 'status',
              label: msg('common.status'),
              width: '120px',
              render: (e) => (
                <StatusPill tone={phaseTone(e.attributes.status)} label={e.attributes.status ?? msg('common.unknown')} />
              ),
            },
            {
              id: 'version',
              label: dm('services.discovery.version'),
              width: '96px',
              render: (e) => <span className="data-mono">{e.attributes.version}</span>,
            },
            { id: 'lease', label: dm('services.discovery.lease'), width: '170px', render: (e) => <LeaseCountdown iso={e.attributes.lease_expires_at} /> },
            {
              id: 'agents',
              label: dm('services.discovery.agents'),
              width: '64px',
              align: 'end',
              render: (e) => <span className="data-num">{list(e.attributes.agents).length}</span>,
            },
            {
              id: 'jobs',
              label: dm('services.discovery.jobs'),
              width: '56px',
              align: 'end',
              render: (e) => <span className="data-num">{list(e.attributes.jobs).length}</span>,
            },
          ],
          emptyTitle: dm('services.discovery.instancesEmptyTitle'),
          emptyText: dm('services.discovery.instancesEmptyText'),
        },
  summary: (entry) => entry.attributes.summary,
  facts: (detail) => [
    {
      label: msg('common.status'),
      value: <StatusPill tone={phaseTone(detail.entry.attributes.status)} label={detail.entry.attributes.status ?? '—'} />,
    },
    { label: dm('services.discovery.version'), value: <span className="data-mono">{detail.entry.attributes.version}</span> },
    { label: dm('services.discovery.lease'), value: <LeaseCountdown iso={detail.entry.attributes.lease_expires_at} /> },
  ],
  preview: (detail) => (detail.view?.type === 'status' ? <DiscoveryPreview detail={detail} /> : null),
  deleteWarning: () => dm('services.discovery.deleteWarning'),
};
