'use client';

import { Fragment, useState } from 'react';
import { useTranslations } from 'next-intl';
import { formatCount, formatMs } from './system-format';
import { averageLatency, serviceTone } from './system-model';
import type { KernelServiceStatus, KernelServicesView } from './system-types';
import { Chips, RowToggle, SourceNotes, Status, toggled } from './system-ui';

/** Kernel services: configured adapters plus live NATS micro-service stats. */
export function SystemServices({ view }: { view: KernelServicesView }) {
  const t = useTranslations('settings.platform.system.services');
  const tc = useTranslations('common');
  const [open, setOpen] = useState<Set<string>>(new Set());
  const statusLabel = (status: KernelServiceStatus) => t(`status.${status}`);

  return (
    <div className="system-tab-body">
      <SourceNotes sources={view.sources} />
      <div className="system-table-wrap">
        <table className="system-table">
          <thead>
            <tr>
              <th>{t('service')}</th>
              <th>{t('adapters')}</th>
              <th>{t('natsService')}</th>
              <th>{tc('status')}</th>
              <th className="system-num">{tc('instances')}</th>
              <th className="system-num">{t('requests')}</th>
              <th className="system-num">{t('errors')}</th>
              <th className="system-num">{t('avgLatency')}</th>
            </tr>
          </thead>
          <tbody>
            {view.services.map((service) => {
              const isOpen = open.has(service.name);
              const requests = service.instances.reduce((n, i) => n + i.requests, 0);
              const errors = service.instances.reduce((n, i) => n + i.errors, 0);
              return (
                <Fragment key={service.name}>
                  <tr className="system-table-row" data-service={service.name}>
                    <td>
                      <RowToggle
                        open={isOpen}
                        disabled={!service.instances.length}
                        onToggle={() => setOpen((s) => toggled(s, service.name))}
                      >
                        {service.name}
                      </RowToggle>
                    </td>
                    <td><Chips values={service.adapters} /></td>
                    <td className="system-mono">{service.nats_service ?? '–'}</td>
                    <td><Status tone={serviceTone(service.status)} label={statusLabel(service.status)} /></td>
                    <td className="system-num">{service.instances.length}</td>
                    <td className="system-num">{formatCount(requests)}</td>
                    <td className="system-num">{formatCount(errors)}</td>
                    <td className="system-num">{formatMs(averageLatency(service.instances))}</td>
                  </tr>
                  {isOpen && (
                    <tr className="system-table-detail">
                      <td colSpan={8}>
                        {service.instances.map((instance) => (
                          <div key={instance.instance_id} className="system-detail-block">
                            <p className="system-detail-title">
                              <span className="system-mono">{instance.instance_id}</span>
                              <span className="system-detail-meta">
                                {t('started', { version: instance.version, started: instance.started })}
                              </span>
                            </p>
                            <table className="system-table system-table-nested">
                              <thead>
                                <tr>
                                  <th>{t('endpoint')}</th>
                                  <th>{t('subject')}</th>
                                  <th className="system-num">{t('requests')}</th>
                                  <th className="system-num">{t('errors')}</th>
                                  <th className="system-num">{t('avg')}</th>
                                  <th>{t('lastError')}</th>
                                </tr>
                              </thead>
                              <tbody>
                                {instance.endpoints.map((endpoint) => (
                                  <tr key={endpoint.subject}>
                                    <td>{endpoint.name}</td>
                                    <td className="system-mono">{endpoint.subject}</td>
                                    <td className="system-num">{formatCount(endpoint.requests)}</td>
                                    <td className="system-num">{formatCount(endpoint.errors)}</td>
                                    <td className="system-num">{formatMs(endpoint.average_ms)}</td>
                                    <td>{endpoint.last_error || '–'}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        ))}
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="system-footnote">
        {t('footnote')}
      </p>
    </div>
  );
}
