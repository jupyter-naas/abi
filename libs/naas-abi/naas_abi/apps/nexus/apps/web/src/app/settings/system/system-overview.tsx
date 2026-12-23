'use client';

import { useTranslations } from 'next-intl';
import { Card } from '@/components/ui/card';
import { KpiCard } from '@/components/ui/kpi-card';
import { formatCount, formatPair, sourceLabel } from './system-format';
import type { Overview } from './system-types';
import { StatusDot } from './system-ui';
import { useText } from '@/i18n/message';
import { ltrText } from '@/i18n/bidi';

export function SystemOverview({ overview }: { overview: Overview }) {
  const t = useTranslations('settings.platform.system.overview');
  const tc = useTranslations('common');
  const text = useText();
  const remoteTotal = Object.values(overview.remote_modules).reduce((n, c) => n + c, 0);
  const ready = overview.remote_modules.READY ?? 0;
  const server = overview.server;

  return (
    <div className="system-tab-body">
      <Card title={t('atAGlance')}>
        <div className="system-kpis">
          <KpiCard
            label={t('kernelServing')}
            value={formatPair(overview.serving_services, overview.kernel_services)}
            hint={t('natsInstances', { count: overview.service_instances })}
          />
          <KpiCard label={t('requestsServed')} value={formatCount(overview.requests)} hint={t('sinceStarted')} />
          <KpiCard label={t('engineModules')} value={overview.engine_modules} />
          <KpiCard label={t('remoteModules')} value={remoteTotal} hint={t('readyOf', { ready, total: remoteTotal })} />
          <KpiCard
            label="NATS"
            value={server ? server.version : '–'}
            hint={server ? t('natsHint', { connections: server.connections, uptime: ltrText(server.uptime) }) : t('monitoringUnavailable')}
          />
          <KpiCard
            label={t('tracing')}
            value={overview.telemetry?.enabled ? t('on') : tc('off')}
            hint={
              overview.telemetry?.enabled ? (
                <>
                  {overview.telemetry.service_name}
                  {overview.telemetry.ui_url && (
                    <>
                      {' · '}
                      <a className="system-link" data-trace-ui href={overview.telemetry.ui_url} target="_blank" rel="noreferrer">
                        {t('openJaeger')}
                      </a>
                    </>
                  )}
                </>
              ) : (
                t('telemetryOff')
              )
            }
          />
          <KpiCard
            label="JetStream"
            value={t('streams', { count: overview.jetstream_streams })}
            hint={t('jetstreamHint', { consumers: overview.jetstream_consumers, messages: formatCount(overview.jetstream_messages) })}
          />
        </div>
      </Card>
      <Card title={t('sources')} description={t('sourcesDescription')}>
        <ul className="system-sources">
          {Object.entries(overview.sources).map(([source, status]) => (
            <li key={source} className="system-source-row" data-source={source}>
              <StatusDot tone={status.available ? 'ok' : 'error'} />
              <span className="system-source-name">{text(sourceLabel(source))}</span>
              <span className="system-source-reason">{status.available ? t('reachable') : status.reason}</span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
