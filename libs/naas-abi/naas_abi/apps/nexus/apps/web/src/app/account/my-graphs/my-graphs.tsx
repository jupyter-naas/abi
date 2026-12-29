'use client';

/**
 * Account › My graphs (#2347): what the platform holds about the signed-in person, in one network
 * with them in the middle. It is Network › Explore over all their graphs at once (today what they
 * may do, "My access"): the same individual in two graphs is one card. Read only, and theirs
 * alone. What they did lately is no graph: it is read from their activity when they are selected.
 */
import { useCallback, useState } from 'react';
import { useTranslations } from 'next-intl';
import { GraphExploreMode } from '@/components/graph/explorer/graph-explore-mode';
import { NetworkBar, type NetworkBarSlots } from '@/components/graph/explorer/graph-network-bar';
import { LoadError, Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useClassBuckets } from '@/hooks/use-class-buckets';
import { useExplorerCatalog } from '@/hooks/use-explorer-catalog';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { explorerRequest, type ExplorerClass, type ExplorerTarget } from '@/lib/graph-explorer';
import { emptyExploration, type ExplorationOpening, type ExplorationState } from '@/lib/graph-exploration';
import { AccountPageHeader } from '../components/account-page-header';
import { RecentActivity } from './recent-activity';
import '@/components/ontology/ontology-page.css';
import '@/components/graph/explorer/graph-explorer.css';

const TARGET: ExplorerTarget = { scope: 'me' };
const OPENING = explorerRequest(TARGET, 'opening', {});
const NO_CLASSES: ExplorerClass[] = [];
const noClasses = () => [];
const bar = (slots: NetworkBarSlots = {}) => <NetworkBar mode="explore" onMode={() => undefined} modes={false} {...slots} />;

export function MyGraphs() {
  const t = useTranslations('account.myGraphs');
  const { data, error, retry } = useGraphRequest<ExplorationOpening>(OPENING.endpoint, OPENING.body);
  return (
    <div className="flex min-h-full flex-col gap-4 text-foreground">
      <AccountPageHeader title={t('title')} subtitle={t('subtitle')} />
      {error ? (
        <LoadError onRetry={retry}>{error}</LoadError>
      ) : !data ? (
        <Loading label={t('loading')} />
      ) : data.items.length ? (
        <MyNetwork opening={data} />
      ) : (
        <Notice>{t('empty')}</Notice>
      )}
    </div>
  );
}

function MyNetwork({ opening }: { opening: ExplorationOpening }) {
  const t = useTranslations('account.myGraphs');
  // Not kept from one visit to the next: it opens on the person, as they are now.
  const [state, setState] = useState<ExplorationState>(() => emptyExploration(opening.graph_uris[0]));
  // The classes give each card its colour.
  const { data: catalog } = useExplorerCatalog(TARGET);
  const { bucketOf } = useClassBuckets(null, catalog?.classes ?? NO_CLASSES);
  const about = useCallback((uri: string) => (uri === opening.uri ? <RecentActivity /> : null), [opening.uri]);
  return (
    <div className="graph-network-workspace" data-mode="explore" data-my-graphs>
      <GraphExploreMode
        bar={bar}
        target={TARGET}
        graphUri={opening.graph_uris[0]}
        graphLabel={t('title')}
        bucketOf={bucketOf}
        state={state}
        setState={setState}
        seed={`opening:${opening.uri}`}
        bucketClasses={noClasses}
        opening={opening}
        about={about}
        filtersOpen={false}
        ctrlWheelZoom
      />
    </div>
  );
}
