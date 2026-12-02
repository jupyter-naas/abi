'use client';

/**
 * A collection of the workspace: the shared collection page (`components/vectors`) over the
 * workspace's vectors API. The tab is the URL's (`?tab=`). Owners and admins delete vectors in
 * the workspace's own collections; the platform admin drops a collection.
 */
import { useCallback, useMemo } from 'react';
import { useParams, usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Header } from '@/components/shell/header';
import { toast } from '@/components/ui/toast';
import {
  DEFAULT_COLLECTION_TAB,
  VectorCollectionPage,
  collectionTab,
  type CollectionTab,
} from '@/components/vectors/vector-collection-page';
import { useVectorsStore, vectorsApiFor } from '@/stores/vectors';
import { useWorkspaceStore } from '@/stores/workspace';
import { useCanDropCollections, useCanWriteVectors } from '../lib/vectors-access';
import { vectorsCatalogPath } from '../lib/vectors-route';
import '../vectors.css';

function param(value: string | string[] | undefined): string {
  if (typeof value !== 'string') return '';
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

export default function VectorCollection() {
  const params = useParams();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const name = param(params?.collection);
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const fetchCollections = useVectorsStore((s) => s.fetchCollections);
  const canWrite = useCanWriteVectors();
  const canDrop = useCanDropCollections();
  const api = useMemo(() => (workspaceId ? vectorsApiFor(workspaceId) : null), [workspaceId]);

  const tab = collectionTab(searchParams?.get('tab'));
  const openTab = useCallback(
    (next: CollectionTab) => {
      const query = new URLSearchParams(searchParams?.toString() ?? '');
      if (next === DEFAULT_COLLECTION_TAB) query.delete('tab');
      else query.set('tab', next);
      const search = query.toString();
      router.replace(search ? `${pathname}?${search}` : pathname, { scroll: false });
    },
    [router, pathname, searchParams],
  );
  const back = useCallback(() => router.push(vectorsCatalogPath(workspaceId)), [router, workspaceId]);

  return (
    <div className="vectors-root">
      <Header title="Vectors" subtitle={name} />
      <div className="vectors-body">
        {api && name ? (
          <VectorCollectionPage
            api={api}
            name={name}
            workspaceId={workspaceId}
            canWrite={canWrite}
            canDrop={canDrop}
            onBack={back}
            tab={tab}
            onTabChange={openTab}
            onModelChanged={() => void fetchCollections(workspaceId)}
            onDropped={() => {
              toast.success(`${name} deleted`);
              void fetchCollections(workspaceId);
              back();
            }}
          />
        ) : null}
      </div>
    </div>
  );
}
