'use client';

import './data/data.css';

import { Fragment, useMemo, useState } from 'react';
import { Trash2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { ltrText } from '@/i18n/bidi';
import { useText } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { createDataApi, type DataApi } from './data/data-api';
import type { ResourceEntry } from './data/data-types';
import { DeleteDialog } from './data/dialogs';
import { formatExpiry } from './system-format';
import { groupRemoteModules, moduleTone } from './system-model';
import type { ModulesView } from './system-types';
import { Chips, JobList, RowToggle, SourceNotes, Status, toggled } from './system-ui';

/** A discovery instance as the Data tab names it (``<module>/<instance>``). */
function instanceEntry(moduleId: string, instanceId: string): ResourceEntry {
  return {
    id: `${moduleId}/${instanceId}`,
    name: instanceId,
    kind: 'item',
    actions: ['read', 'delete'],
    size: null,
    modified: null,
    attributes: {},
  };
}

/** Modules loaded in the engine, and module instances registered in NATS discovery.
 * An instance can be evicted (crashed or stuck registrations): typed confirmation,
 * audited by the API like a Data tab delete. */
export function SystemModules({
  view,
  api: injected,
  onChanged,
}: {
  view: ModulesView;
  api?: DataApi;
  onChanged?: () => void;
}) {
  const t = useTranslations('settings.platform.system.modules');
  const tc = useTranslations('common');
  const text = useText();
  const api = useMemo(() => injected ?? createDataApi(), [injected]);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [evicting, setEvicting] = useState<ResourceEntry | null>(null);
  const groups = groupRemoteModules(view.remote);

  const evict = async (typed: string) => {
    if (!evicting) return null;
    const result = await api.remove('discovery', evicting.id, typed);
    if (!result.ok) return result;
    setEvicting(null);
    onChanged?.();
    return null;
  };

  return (
    <div className="system-tab-body">
      <Card title={t('engineTitle')} description={t('engineDescription')} bodyClassName="space-y-3">
        {view.engine.length === 0 ? (
          <p className="system-empty">{t('noEngine')}</p>
        ) : (
          <div className="system-table-wrap">
            <table className="system-table">
              <thead>
                <tr>
                  <th>{tc('module')}</th>
                  <th>{tc('name')}</th>
                  <th className="system-num">{tc('agents')}</th>
                  <th className="system-num">{t('orchestrations')}</th>
                  <th className="system-num">{tc('ontologies')}</th>
                  <th>{t('jobs')}</th>
                </tr>
              </thead>
              <tbody>
                {view.engine.map((module) => (
                  <tr key={module.module_id} className="system-table-row" data-engine-module={module.module_id}>
                    <td className="system-mono">{module.module_id}</td>
                    <td title={module.description || undefined}>{module.name || '–'}</td>
                    <td className="system-num">{module.agents}</td>
                    <td className="system-num">{module.orchestrations}</td>
                    <td className="system-num">{module.ontologies}</td>
                    <td><JobList jobs={module.jobs} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title={t('remoteTitle')} description={t('remoteDescription')} bodyClassName="space-y-3">
        <SourceNotes sources={view.sources} />
        {groups.length === 0 ? (
          view.sources.discovery?.available !== false && (
            <p className="system-empty">{t('noRemote')}</p>
          )
        ) : (
          <div className="system-table-wrap">
            <table className="system-table">
              <thead>
                <tr>
                  <th>{tc('module')}</th>
                  <th>{tc('instances')}</th>
                  <th>{tc('version')}</th>
                  <th>{tc('agents')}</th>
                  <th>{t('jobs')}</th>
                  <th>{t('nextLeaseExpiry')}</th>
                </tr>
              </thead>
              <tbody>
                {groups.map((group) => {
                  const isOpen = open.has(group.module_id);
                  return (
                    <Fragment key={group.module_id}>
                      <tr className="system-table-row" data-remote-module={group.module_id}>
                        <td>
                          <RowToggle open={isOpen} onToggle={() => setOpen((s) => toggled(s, group.module_id))}>
                            {group.module_id}
                          </RowToggle>
                        </td>
                        <td>
                          <span className="system-chips">
                            {Object.entries(group.statuses).map(([status, count]) => (
                              <Status key={status} tone={moduleTone(status)} label={ltrText(`${count} ${status}`)} />
                            ))}
                          </span>
                        </td>
                        <td className="system-mono">{group.versions.join(', ')}</td>
                        <td><Chips values={group.agents} /></td>
                        <td><JobList jobs={group.jobs} /></td>
                        <td>{text(formatExpiry(group.soonestExpiry))}</td>
                      </tr>
                      {isOpen && (
                        <tr className="system-table-detail">
                          <td colSpan={6}>
                            <table className="system-table system-table-nested">
                              <thead>
                                <tr>
                                  <th>{tc('instance')}</th>
                                  <th>{tc('status')}</th>
                                  <th>{tc('version')}</th>
                                  <th>{t('contract')}</th>
                                  <th>{t('leaseExpiry')}</th>
                                  <th aria-label={tc('actions')} />
                                </tr>
                              </thead>
                              <tbody>
                                {group.instances.map((instance) => (
                                  <tr key={instance.instance_id}>
                                    <td className="system-mono">{instance.instance_id}</td>
                                    <td><Status tone={moduleTone(instance.status)} label={instance.status} /></td>
                                    <td className="system-mono">{instance.package_version}</td>
                                    <td>v{instance.contract_major}</td>
                                    <td>{text(formatExpiry(instance.expires_at))}</td>
                                    <td className="system-num">
                                      <Button
                                        variant="destructive-ghost"
                                        size="sm"
                                        aria-label={t('evictLabel', { instance: instance.instance_id })}
                                        title={t('evictTitle')}
                                        onClick={() => setEvicting(instanceEntry(group.module_id, instance.instance_id))}
                                      >
                                        <Trash2 size={13} aria-hidden="true" /> {t('evict')}
                                      </Button>
                                    </td>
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
        )}
      </Card>
      {evicting && (
        <DeleteDialog
          entry={evicting}
          noun={t('evictNoun')}
          verb="evict"
          warning={t('evictWarning')}
          onConfirm={evict}
          onClose={() => setEvicting(null)}
        />
      )}
    </div>
  );
}
