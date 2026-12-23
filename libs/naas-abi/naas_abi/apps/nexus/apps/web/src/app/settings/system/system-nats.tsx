'use client';

import { Fragment, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Card } from '@/components/ui/card';
import { Ltr } from '@/components/ui/ltr';
import { ltrText } from '@/i18n/bidi';
import { KpiCard } from '@/components/ui/kpi-card';
import { Loading } from '@/components/ui/spinner';
import type { Loaded } from './system-api';
import { formatBytes, formatCount, sourceLabel } from './system-format';
import type { JetStreamSummary, NatsConnection, NatsServer } from './system-types';
import { RowToggle, SourceNote, toggled } from './system-ui';

type Resource<T> = Loaded<T> | null;

function Unavailable({ state }: { state: Exclude<Resource<unknown>, null | { ok: true }> }) {
  return <SourceNote label={sourceLabel(state.source ?? 'nats_monitor')} reason={state.reason} />;
}

function ServerSummary({ server }: { server: NatsServer }) {
  const t = useTranslations('settings.platform.system.nats');
  const tCommon = useTranslations('common');
  return (
    <div className="system-kpis">
      <KpiCard label={tCommon('version')} value={server.version} hint={server.server_name || server.server_id} />
      <KpiCard label={t('uptime')} value={server.uptime} />
      <KpiCard label={t('connections')} value={formatCount(server.connections)} hint={t('sinceStart', { count: formatCount(server.total_connections) })} />
      <KpiCard label={t('subscriptions')} value={formatCount(server.subscriptions)} />
      <KpiCard label={t('messagesInOut')} value={ltrText(`${formatCount(server.in_msgs)} / ${formatCount(server.out_msgs)}`)} />
      <KpiCard label={t('bytesInOut')} value={ltrText(`${formatBytes(server.in_bytes)} / ${formatBytes(server.out_bytes)}`)} />
      <KpiCard label={t('memoryCpu')} value={ltrText(`${formatBytes(server.mem_bytes)} / ${server.cpu_percent}%`)} />
      <KpiCard label={t('slowConsumers')} value={formatCount(server.slow_consumers)} />
      <KpiCard label={t('maxPayload')} value={formatBytes(server.max_payload)} hint={server.jetstream ? t('jetstreamOn') : t('jetstreamOff')} />
    </div>
  );
}

function Connections({ connections }: { connections: NatsConnection[] }) {
  const t = useTranslations('settings.platform.system.nats');
  const tc = useTranslations('common');
  return (
    <div className="system-table-wrap">
      <table className="system-table">
        <thead>
          <tr>
            <th className="system-num">CID</th>
            <th>{tc('name')}</th>
            <th>{t('address')}</th>
            <th>{t('client')}</th>
            <th>{t('uptime')}</th>
            <th>RTT</th>
            <th className="system-num">{t('subs')}</th>
            <th className="system-num">{t('msgsInOut')}</th>
            <th className="system-num">{t('bytesInOut')}</th>
            <th className="system-num">{t('pending')}</th>
          </tr>
        </thead>
        <tbody>
          {connections.map((c) => (
            <tr key={c.cid} className="system-table-row" data-connection={c.cid}>
              <td className="system-num">{c.cid}</td>
              <td className={c.name ? 'system-mono' : 'system-empty-cell'}>{c.name || t('unnamed')}</td>
              <td className="system-mono"><Ltr>{c.ip}:{c.port}</Ltr></td>
              <td>{c.lang} {c.version}</td>
              <td>{c.uptime}</td>
              <td>{c.rtt || '–'}</td>
              <td className="system-num">{formatCount(c.subscriptions)}</td>
              <td className="system-num"><Ltr>{formatCount(c.in_msgs)} / {formatCount(c.out_msgs)}</Ltr></td>
              <td className="system-num"><Ltr>{formatBytes(c.in_bytes)} / {formatBytes(c.out_bytes)}</Ltr></td>
              <td className="system-num">{formatBytes(c.pending_bytes)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function JetStream({ summary }: { summary: JetStreamSummary }) {
  const t = useTranslations('settings.platform.system.nats');
  const [open, setOpen] = useState<Set<string>>(new Set());
  return (
    <>
      <div className="system-kpis">
        <KpiCard label={t('streams')} value={summary.streams.length} />
        <KpiCard label={t('consumers')} value={summary.consumers} />
        <KpiCard label={t('messages')} value={formatCount(summary.messages)} />
        <KpiCard label={t('storage')} value={formatBytes(summary.storage_bytes)} hint={t('inMemory', { size: formatBytes(summary.memory_bytes) })} />
        <KpiCard label={t('apiRequests')} value={formatCount(summary.api_requests)} hint={t('errors', { count: formatCount(summary.api_errors) })} />
      </div>
      <div className="system-table-wrap">
        <table className="system-table">
          <thead>
            <tr>
              <th>{t('stream')}</th>
              <th>{t('kind')}</th>
              <th>{t('subjects')}</th>
              <th className="system-num">{t('messages')}</th>
              <th className="system-num">{t('bytes')}</th>
              <th className="system-num">{t('seq')}</th>
              <th className="system-num">{t('consumers')}</th>
            </tr>
          </thead>
          <tbody>
            {summary.streams.map((stream) => {
              const isOpen = open.has(stream.name);
              return (
                <Fragment key={stream.name}>
                  <tr className="system-table-row" data-stream={stream.name}>
                    <td>
                      <RowToggle
                        open={isOpen}
                        disabled={!stream.consumers.length}
                        onToggle={() => setOpen((s) => toggled(s, stream.name))}
                      >
                        {stream.name}
                      </RowToggle>
                    </td>
                    <td><span className="system-chip system-chip-muted">{stream.kind}</span></td>
                    <td className="system-mono">{stream.subjects.join(', ')}</td>
                    <td className="system-num">{formatCount(stream.messages)}</td>
                    <td className="system-num">{formatBytes(stream.bytes)}</td>
                    <td className="system-num">{stream.first_seq}–{stream.last_seq}</td>
                    <td className="system-num">{stream.consumer_count}</td>
                  </tr>
                  {isOpen && (
                    <tr className="system-table-detail">
                      <td colSpan={7}>
                        <table className="system-table system-table-nested">
                          <thead>
                            <tr>
                              <th>{t('consumer')}</th>
                              <th>{t('filter')}</th>
                              <th className="system-num">{t('pending')}</th>
                              <th className="system-num">{t('ackPending')}</th>
                              <th className="system-num">{t('redelivered')}</th>
                              <th className="system-num">{t('waiting')}</th>
                            </tr>
                          </thead>
                          <tbody>
                            {stream.consumers.map((consumer) => (
                              <tr key={consumer.name}>
                                <td className="system-mono">{consumer.name}</td>
                                <td className="system-mono">{consumer.filter_subject || '–'}</td>
                                <td className="system-num">{formatCount(consumer.pending)}</td>
                                <td className="system-num">{formatCount(consumer.ack_pending)}</td>
                                <td className="system-num">{formatCount(consumer.redelivered)}</td>
                                <td className="system-num">{formatCount(consumer.waiting)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}

/** The broker as its HTTP monitoring endpoint sees it: server, connections, JetStream. */
export function SystemNats({
  server,
  connections,
  jetstream,
}: {
  server: Resource<NatsServer>;
  connections: Resource<NatsConnection[]>;
  jetstream: Resource<JetStreamSummary>;
}) {
  const t = useTranslations('settings.platform.system.nats');
  return (
    <div className="system-tab-body">
      <Card title={t('serverTitle')} description={t('serverDescription')} bodyClassName="space-y-3">
        {server === null ? <Loading /> : server.ok ? <ServerSummary server={server.data} /> : <Unavailable state={server} />}
      </Card>
      <Card title={t('connections')} description={t('connectionsDescription')} bodyClassName="space-y-3">
        {connections === null ? (
          <Loading />
        ) : connections.ok ? (
          <Connections connections={connections.data} />
        ) : (
          <Unavailable state={connections} />
        )}
      </Card>
      <Card title={t('jetstreamTitle')} description={t('jetstreamDescription')} bodyClassName="space-y-3">
        {jetstream === null ? <Loading /> : jetstream.ok ? <JetStream summary={jetstream.data} /> : <Unavailable state={jetstream} />}
      </Card>
    </div>
  );
}
