'use client';

import { useEffect, useState } from 'react';
import { FileCog } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Ltr } from '@/components/ui/ltr';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';
import { authFetch } from '@/stores/auth';

interface SeedRow {
  kind: string;
  value: string;
  /** Config path, e.g. nexus_config.organizations[acme].workspaces[ops].agents[0]. */
  source: string;
}

interface WorkspaceConfiguration {
  organization_id: string | null;
  /** The deployment's enabled features. */
  features: string[];
  seeds: SeedRow[];
}

/** The kinds of seed the page names (`settings.workspace.general.configuration.kinds`); others show as sent. */
const SEED_KINDS = [
  'default_agent',
  'agent',
  'app',
  'ontology',
  'graph_read_all',
  'graph_read',
  'graph_write',
  'map_feed',
  'basemap',
] as const;
type SeedKind = (typeof SEED_KINDS)[number];
const isSeedKind = (kind: string): kind is SeedKind => (SEED_KINDS as readonly string[]).includes(kind);

/**
 * Config preseeding (Settings > General, admins): what the deployment config loads into the
 * workspace. The seeds are owned by ``nexus_config.organizations[].workspaces[]`` in the config
 * and follow it after an API restart. The modules it offers are Access › Modules.
 */
export function WorkspaceConfiguration({ workspaceId }: { workspaceId: string }) {
  const t = useTranslations('settings.workspace.general.configuration');
  const tc = useTranslations('common');
  const [config, setConfig] = useState<WorkspaceConfiguration | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    setConfig(null);
    setError('');
    (async () => {
      const res = await authFetch(`/api/workspaces/${workspaceId}/configuration`);
      if (!res.ok) throw new Error(t('loadFailedStatus', { status: res.status }));
      return (await res.json()) as WorkspaceConfiguration;
    })()
      .then((next) => {
        if (!cancelled) setConfig(next);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(
            err instanceof Error && err.message
              ? err.message
              : t('loadFailed')
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, t]);

  return (
    <>
      {error && <Notice tone="error">{error}</Notice>}


      <Card
        title={
          <span className="flex items-center gap-2">
            <FileCog size={16} className="text-muted-foreground" />
            {t('title')}
          </span>
        }
        description={t('description')}
      >
        {!config ? (
          !error && <p className="text-sm text-muted-foreground">{t('loading')}</p>
        ) : config.seeds.length === 0 ? (
          <EmptyState framed
            icon={<FileCog size={20} />}
            title={t('empty.title')}
            description={t('empty.description')}
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-xs text-muted-foreground">
                  <th className="py-2 pe-3 text-start font-medium">{tc('type')}</th>
                  <th className="py-2 pe-3 text-start font-medium">{t('columns.seeded')}</th>
                  <th className="py-2 text-start font-medium">{t('columns.path')}</th>
                </tr>
              </thead>
              <tbody>
                {config.seeds.map((row) => (
                  <tr key={row.source} className="border-t border-border">
                    <td className="whitespace-nowrap py-2 pe-3 text-muted-foreground">
                      {isSeedKind(row.kind) ? t(`kinds.${row.kind}`) : row.kind}
                    </td>
                    <td className="break-all py-2 pe-3 font-medium text-foreground">
                      {row.value}
                    </td>
                    <td className="break-all py-2 font-mono text-xs text-muted-foreground">
                      <Ltr>{row.source}</Ltr>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
