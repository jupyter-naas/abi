'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import { ExternalLink } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { Ltr } from '@/components/ui/ltr';
import { Badge } from '@/components/ui/badge';
import { SettingsFilterSelect, SettingsPageHeader, SettingsTableToolbar, settingsTable } from '@/components/settings/settings-ui';
import { Loading } from '@/components/ui/spinner';
import { Notice } from '@/components/ui/notice';
import { TablePager, usePagedRows } from '@/components/settings/users-table/table-pager';
import { buildServiceUrl, resolveServiceHost } from '@/lib/docker-services';
import { describePlatformServices, type ConfiguredService } from '@/lib/platform-services';
import { authFetch } from '@/stores/auth';
import { useText } from '@/i18n/message';
import { orgSettingsSectionPath } from '../lib/nav';
import { ServicesForbidden } from './services-forbidden';

type LoadState =
  | { status: 'loading' }
  | { status: 'forbidden' }
  | { status: 'error'; reason: 'missing' | 'status' | 'network'; code?: number }
  | { status: 'ready'; services: ConfiguredService[] };

/**
 * The platform services set in config.yaml, with their provider (adapter) and the URL
 * of the web UI that manages them. A row with a web UI opens that service's page.
 */
export default function ServicesSettingsPage() {
  const router = useRouter();
  const t = useTranslations('settings.organization.services');
  const tc = useTranslations('common');
  const text = useText();
  const orgId = useParams()?.orgId as string;
  const [state, setState] = useState<LoadState>({ status: 'loading' });
  const [searchQuery, setSearchQuery] = useState('');
  const [providerFilter, setProviderFilter] = useState('all');
  const [webUiFilter, setWebUiFilter] = useState('all');

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await authFetch('/api/admin/services');
        if (cancelled) return;
        if (res.status === 401 || res.status === 403) {
          setState({ status: 'forbidden' });
        } else if (!res.ok) {
          setState({
            status: 'error',
            ...(res.status === 404 ? { reason: 'missing' as const } : { reason: 'status' as const, code: res.status }),
          });
        } else {
          setState({ status: 'ready', services: await res.json() });
        }
      } catch {
        if (!cancelled) setState({ status: 'error', reason: 'network' });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const host = resolveServiceHost();
  const services = describePlatformServices(state.status === 'ready' ? state.services : []).map((service) => ({
    ...service,
    url: service.webUi ? buildServiceUrl(service.webUi, host) : null,
  }));
  const providers = Array.from(new Set(services.flatMap((service) => service.adapters))).sort();
  const query = searchQuery.trim().toLowerCase();
  const filteredServices = services.filter((service) => {
    if (providerFilter !== 'all' && !service.adapters.includes(providerFilter)) return false;
    if (webUiFilter === 'yes' && !service.url) return false;
    if (webUiFilter === 'no' && service.url) return false;
    return (
      !query ||
      [text(service.label), service.id, text(service.description), service.url ?? '', ...service.adapters]
        .join(' ')
        .toLowerCase()
        .includes(query)
    );
  });
  // 20 a page: the search and the filters reach every service, and a change of them goes back to
  // the first page.
  const paged = usePagedRows(filteredServices, JSON.stringify([searchQuery, providerFilter, webUiFilter]));

  if (state.status === 'loading') return <Loading />;
  if (state.status === 'forbidden') return <ServicesForbidden />;

  const servicePath = (webUiId: string) => `${orgSettingsSectionPath(orgId, 'services')}/${webUiId}`;

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={t('title')}
        badge={services.length}
        description={t('subtitle')}
      />

      {state.status === 'error' && (
        <Notice tone="error">
          {state.reason === 'missing'
            ? t('error.missing')
            : state.reason === 'status'
              ? t('error.status', { status: state.code ?? 0 })
              : t('error.network')}
        </Notice>
      )}

      <div className="space-y-4">
        <SettingsTableToolbar
          search={searchQuery}
          onSearchChange={setSearchQuery}
          searchPlaceholder={t('searchPlaceholder')}
          filters={
            <>
              <SettingsFilterSelect
                label={t('provider')}
                value={providerFilter}
                onChange={setProviderFilter}
                options={[
                  { value: 'all', label: t('allProviders') },
                  ...providers.map((provider) => ({ value: provider, label: provider })),
                ]}
              />
              <SettingsFilterSelect
                label={t('webUi')}
                value={webUiFilter}
                onChange={setWebUiFilter}
                options={[
                  { value: 'all', label: t('allServices') },
                  { value: 'yes', label: t('withWebUi') },
                  { value: 'no', label: t('withoutWebUi') },
                ]}
              />
            </>
          }
          meta={t('meta', {
            filtered: filteredServices.length === services.length ? 'all' : 'some',
            shown: filteredServices.length,
            total: services.length,
            web: services.filter((service) => service.url).length,
          })}
        />
        <div className={settingsTable.wrapper}>
          <table className={settingsTable.table}>
            <thead>
              <tr className={settingsTable.headRow}>
                <th className={settingsTable.th}>{t('column.service')}</th>
                <th className={cn(settingsTable.th, 'w-40')}>{t('provider')}</th>
                <th className={settingsTable.th}>URL</th>
                <th className={settingsTable.th}>{tc('description')}</th>
              </tr>
            </thead>
            <tbody>
              {filteredServices.length === 0 && (
                <tr>
                  <td colSpan={4} className="p-8 text-center text-muted-foreground">
                    {services.length === 0 ? t('empty') : t('noMatch')}
                  </td>
                </tr>
              )}
              {paged.pageRows.map((service) => {
                const Icon = service.icon;
                const webUi = service.webUi;
                return (
                  <tr
                    key={service.id}
                    data-service={service.id}
                    className={cn(settingsTable.row, webUi && 'cursor-pointer')}
                    onClick={webUi ? () => router.push(servicePath(webUi.id)) : undefined}
                    title={webUi ? t('open', { name: webUi.label }) : undefined}
                  >
                    <td className={settingsTable.td}>
                      <div className="flex items-center gap-3">
                        <div className="flex h-9 w-9 shrink-0 items-center justify-center bg-muted">
                          <Icon size={16} className="text-muted-foreground" />
                        </div>
                        <div className="min-w-0">
                          {webUi ? (
                            <Link
                              href={servicePath(webUi.id)}
                              onClick={(event) => event.stopPropagation()}
                              className="font-medium hover:underline"
                            >
                              {text(service.label)}
                            </Link>
                          ) : (
                            <p className="font-medium">{text(service.label)}</p>
                          )}
                          <p className="font-mono text-xs text-muted-foreground"><Ltr>{service.id}</Ltr></p>
                        </div>
                      </div>
                    </td>
                    <td className={settingsTable.td}>
                      {service.adapters.length > 0 ? (
                        <div className="flex flex-wrap gap-1">
                          {service.adapters.map((adapter) => (
                            <Badge key={adapter} variant="outline" className="font-mono">
                              {adapter}
                            </Badge>
                          ))}
                        </div>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className={settingsTable.td}>
                      {service.url ? (
                        <a
                          href={service.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          onClick={(event) => event.stopPropagation()}
                          title={t('openInTab', { name: webUi?.label ?? '' })}
                          className="inline-flex items-center gap-1 break-all font-mono text-xs text-muted-foreground hover:text-foreground hover:underline"
                        >
                          <Ltr>{service.url}</Ltr>
                          <ExternalLink size={12} className="shrink-0" />
                        </a>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className={cn(settingsTable.td, 'text-muted-foreground')}>{text(service.description)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <TablePager total={filteredServices.length} paged={paged} />
      </div>
    </div>
  );
}
