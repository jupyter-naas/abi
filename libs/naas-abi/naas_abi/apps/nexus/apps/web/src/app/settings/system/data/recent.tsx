'use client';

/** What super admins changed or revealed lately, across services. */
import { useEffect, useState } from 'react';
import { History, type LucideIcon } from 'lucide-react';
import { useTranslations } from 'next-intl';
import type { DataApi, Failure } from './data-api';
import type { AuditEntry } from './data-types';
import { Dialog } from '@/components/ui/dialog';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { HistoryItem, RelativeTime, StatusPill } from './data-ui';
import { groupHistory } from './inspector';
import { SERVICE_ICONS } from '../../lib/nav';
import { SERVICE_PAGES } from '../../lib/service-pages';
import { genericView } from './services/registry';

/** A service's name and icon as the sidebar draws them, without loading its view. */
function serviceIdentity(
  service: string,
  name: (key: (typeof SERVICE_PAGES)[number]['labelKey']) => string
): { label: string; icon: LucideIcon } {
  const page = SERVICE_PAGES.find((p) => p.service === service);
  if (page && Object.hasOwn(SERVICE_ICONS, service)) return { label: name(page.labelKey), icon: SERVICE_ICONS[service] };
  const generic = genericView(service);
  return { label: generic.label, icon: generic.icon };
}

const VERBS: Record<string, string> = { create: 'created', replace: 'replaced', delete: 'deleted', reveal: 'revealed' };

export function RecentChanges({
  api,
  onOpen,
  onClose,
}: {
  api: DataApi;
  onOpen: (service: string, id: string | null) => void;
  onClose: () => void;
}) {
  const tNav = useTranslations('settings.platform.nav.items');
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  useEffect(() => {
    let cancelled = false;
    void api.recent().then((result) => {
      if (cancelled) return;
      if (result.ok) setEntries(result.data.entries);
      else setFailure(result);
    });
    return () => {
      cancelled = true;
    };
  }, [api]);
  const grouped = entries ? groupHistory(entries) : null;
  return (
    <Dialog title="Recent changes" description="Changes and reveals made in any service, from Platform Settings" icon={<History size={18} />} size="lg" onClose={onClose}>
      {failure && <Notice tone="error">{failure.reason}</Notice>}
      {!grouped && !failure && <Loading />}
      {grouped && grouped.length === 0 && (
        <EmptyState
          icon={<History size={22} strokeWidth={1.5} />}
          title="Nothing yet"
          description="Every change and reveal made on a service's page shows up here."
        />
      )}
      {grouped && grouped.length > 0 && (
        <ol className="data-history data-history-wide">
          {grouped.map((e, i) => {
            const view = serviceIdentity(e.service, tNav);
            const Icon = view.icon;
            return (
              <HistoryItem
                key={`${e.at}-${i}`}
                actor={e.actor || e.actor_id}
                line={
                  <>
                    <strong>{e.actor || e.actor_id}</strong> {VERBS[e.operation] ?? e.operation}{' '}
                    <button
                      type="button"
                      className="data-link"
                      onClick={() => onOpen(e.service, e.operation === 'delete' && e.outcome === 'succeeded' ? null : e.resource_id)}
                    >
                      {e.resource_id}
                    </button>
                    {e.outcome === 'failed' && <StatusPill tone="destructive" label="failed" />}
                  </>
                }
                meta={
                  <>
                    <Icon size={12} aria-hidden="true" /> {view.label} · <RelativeTime iso={e.at} />
                  </>
                }
              />
            );
          })}
        </ol>
      )}
    </Dialog>
  );
}
