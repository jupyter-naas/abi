'use client';

/**
 * Platform Settings › Data › Vector store: the workspace feature's Vectors page and collection
 * page (`components/vectors`) over every collection of the vector store, through the platform
 * admin's routes (`createPlatformVectorsApi`), then the data browser for raw changes.
 *
 *   /settings/data/vector-store                          → the collections, as a database
 *   /settings/data/vector-store?collection=c(&tab=…)     → one collection: KPIs, Info · Search · Table
 *   /settings/data/vector-store?browse=1                 → the browser (and ?in=…&item=…)
 *
 * Each collection's Placement is the name of the workspace it is placed in, or "Platform". The
 * platform admin creates collections (placed in no workspace), deletes vectors and drops them.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { FolderOpen, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { toast } from '@/components/ui/toast';
import { VectorsDashboard } from '@/components/vectors/vectors-dashboard';
import { NewCollectionDialog } from '@/components/vectors/new-collection-dialog';
import {
  DEFAULT_COLLECTION_TAB,
  VectorCollectionPage,
  collectionTab,
  type CollectionTab,
} from '@/components/vectors/vector-collection-page';
import { createPlatformVectorsApi, type VectorsApi } from '@/components/vectors/vectors-api';
import { platformPlacementLabel, QDRANT_METADATA_HINT } from '@/components/vectors/vectors-model';
import type { ConfiguredService } from '@/lib/platform-services';
import { authFetch } from '@/stores/auth';
import type { VectorCollection } from '@/components/vectors/vectors-types';
import { SystemFrame, SystemRefresh } from '../../system-frame';
import { ROOT_CRUMB, encodeLocation } from '../data-model';

/** The page's title and subtitle, as every view of it shows them. */
function useFrameText() {
  const t = useTranslations('settings.platform.system.data.dashboards');
  const tNav = useTranslations('settings.platform.nav.items');
  return { t, title: tNav('vectorStore'), subtitle: t('vectorsSubtitle') };
}

/** The browser's location: its root (`browse=1`), or a collection open in it. */
export function vectorsBrowserQuery(collection: string | null): string {
  if (!collection) return 'browse=1';
  const path = [ROOT_CRUMB, { id: collection, label: collection }];
  return encodeLocation({ path, item: null }, new URLSearchParams()).toString();
}

/** A collection's page: `collection=…`, and its tab unless it is the default one (Info). */
export function collectionQuery(name: string, tab: CollectionTab = DEFAULT_COLLECTION_TAB): string {
  const query = new URLSearchParams({ collection: name });
  if (tab !== DEFAULT_COLLECTION_TAB) query.set('tab', tab);
  return query.toString();
}

/** The hint next to the Metadata label: Qdrant's word when the vector store is Qdrant, else none. */
export function metadataHintFor(services: ConfiguredService[] | null | undefined): string | null {
  const store = services?.find((service) => service.id === 'vector_store');
  return store?.adapters.includes('qdrant') ? QDRANT_METADATA_HINT : null;
}

/** The configured vector store's hint (`GET /api/admin/services`); none while unknown or on failure. */
function useMetadataHint(): string | null {
  const [hint, setHint] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    authFetch('/api/admin/services')
      .then(async (response) => {
        if (!response.ok || cancelled) return;
        setHint(metadataHintFor((await response.json()) as ConfiguredService[]));
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);
  return hint;
}

function BrowseButton({ onClick, title }: { onClick: () => void; title: string }) {
  const t = useTranslations('settings.platform.system.data.dashboards');
  return (
    <Button variant="secondary" size="sm" onClick={onClick} title={title} data-action="browse">
      <FolderOpen size={14} aria-hidden="true" />
      {t('browseAndEdit')}
    </Button>
  );
}

function usePlatformNavigation() {
  const router = useRouter();
  const pathname = usePathname();
  const go = useCallback((query: string) => router.push(query ? `${pathname}?${query}` : pathname), [router, pathname]);
  const replace = useCallback(
    (query: string) => router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false }),
    [router, pathname],
  );
  return { go, replace };
}

/** One collection of the vector store: the workspace's collection page, the platform's rights. */
export function PlatformVectorCollection({ api, name, tab }: { api: VectorsApi; name: string; tab: CollectionTab }) {
  const { t, title, subtitle } = useFrameText();
  const { go, replace } = usePlatformNavigation();
  const [reloads, setReloads] = useState(0);
  const metadataHint = useMetadataHint();
  return (
    <SystemFrame title={title} subtitle={subtitle} bare>
      <div className="p-6">
        <VectorCollectionPage
          key={reloads}
          api={api}
          name={name}
          placementOf={platformPlacementLabel}
          canWrite
          canDrop
          metadataHint={metadataHint}
          onBack={() => go('')}
          backLabel={title}
          tab={tab}
          onTabChange={(next) => replace(collectionQuery(name, next))}
          onDropped={() => {
            toast.success(t('collectionDeleted', { name }));
            go('');
          }}
          actions={
            <>
              <BrowseButton
                onClick={() => go(vectorsBrowserQuery(name))}
                title={t('collectionBrowseTitle')}
              />
              <SystemRefresh onClick={() => setReloads((n) => n + 1)} />
            </>
          }
        />
      </div>
    </SystemFrame>
  );
}

/** Every collection of the vector store, as the workspace's Vectors page shows its own. */
export function PlatformVectorsDashboard({ api }: { api: VectorsApi }) {
  const { t, title, subtitle } = useFrameText();
  const { go } = usePlatformNavigation();
  const [collections, setCollections] = useState<VectorCollection[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    api
      .list(controller.signal)
      .then((list) => {
        if (controller.signal.aborted) return;
        setCollections(list);
        setError(null);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : t('collectionsLoadFailed'));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [api, reloads, t]);

  return (
    <SystemFrame title={title} subtitle={subtitle} bare>
      <div className="p-6">
        <VectorsDashboard
          scope="platform"
          title={title}
          collections={collections}
          loading={loading}
          error={error}
          placementOf={platformPlacementLabel}
          onOpen={(collection) => go(collectionQuery(collection.name))}
          actions={
            <>
              <BrowseButton onClick={() => go(vectorsBrowserQuery(null))} title={t('vectorsBrowseTitle')} />
              <SystemRefresh onClick={() => setReloads((n) => n + 1)} />
              <Button size="sm" onClick={() => setCreating(true)} data-action="new-collection">
                <Plus size={14} aria-hidden="true" />
                {t('newCollection')}
              </Button>
            </>
          }
        />
      </div>
      {creating ? (
        <NewCollectionDialog
          api={api}
          taken={collections.map((collection) => collection.name)}
          onClose={() => setCreating(false)}
          onCreated={(created) => {
            setCreating(false);
            toast.success(t('collectionCreated', { name: created.name }));
            go(collectionQuery(created.name));
          }}
        />
      ) : null}
    </SystemFrame>
  );
}

/** The page: a collection when the URL names one, else every collection. */
export function PlatformVectors({ api: injected }: { api?: VectorsApi }) {
  const api = useMemo(() => injected ?? createPlatformVectorsApi(), [injected]);
  const params = useSearchParams();
  const collection = params.get('collection');
  if (collection) return <PlatformVectorCollection api={api} name={collection} tab={collectionTab(params.get('tab'))} />;
  return <PlatformVectorsDashboard api={api} />;
}
