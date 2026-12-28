'use client';

/**
 * Vectors in a workspace: the shared dashboard (`components/vectors`) over the collections the
 * workspace shows (its own, and the others its offer leaves open). New collection is its owners'
 * and admins'. The sidebar's "All models" and "All dimensions" narrow it. Platform Settings › Data ›
 * Vector store renders the same dashboard (#1723).
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Plus } from 'lucide-react';
import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { msg, useText } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { toast } from '@/components/ui/toast';
import { Header } from '@/components/shell/header';
import { VectorsDashboard } from '@/components/vectors/vectors-dashboard';
import { NewCollectionDialog } from '@/components/vectors/new-collection-dialog';
import { workspacePlacement } from '@/components/vectors/collections-database';
import { matchesModelDimension } from '@/components/vectors/vectors-model';
import type { VectorCollection } from '@/components/vectors/vectors-types';
import { useVectorsStore, vectorsApiFor } from '@/stores/vectors';
import { useWorkspaceStore } from '@/stores/workspace';
import { useCanWriteVectors } from './lib/vectors-access';
import { vectorsCollectionPath } from './lib/vectors-route';
import './vectors.css';

export default function VectorsCatalog() {
  const t = useTranslations('vectors.page');
  const text = useText();
  const router = useRouter();
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const collections = useVectorsStore((s) => s.collections);
  const listedFor = useVectorsStore((s) => s.workspaceId);
  const loading = useVectorsStore((s) => s.loading);
  const error = useVectorsStore((s) => s.error);
  const fetchCollections = useVectorsStore((s) => s.fetchCollections);
  const modelDimension = useVectorsStore((s) => s.modelDimension);
  const canWrite = useCanWriteVectors();
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    if (workspaceId) void fetchCollections(workspaceId);
  }, [workspaceId, fetchCollections]);

  const api = useMemo(() => (workspaceId ? vectorsApiFor(workspaceId) : null), [workspaceId]);
  const placementOf = useMemo(() => workspacePlacement(workspaceId, text), [workspaceId, text]);
  const shown = listedFor === workspaceId ? collections : [];
  const include = useCallback(
    (collection: VectorCollection) => matchesModelDimension(collection, modelDimension),
    [modelDimension],
  );
  const open = useCallback(
    (name: string) => router.push(vectorsCollectionPath(workspaceId, name)),
    [router, workspaceId],
  );

  return (
    <div className="vectors-root">
      <Header title={t('title')} />
      <div className="vectors-body">
        <VectorsDashboard
          scope="workspace"
          collections={shown}
          loading={loading}
          error={error}
          workspaceId={workspaceId}
          placementOf={placementOf}
          onOpen={(collection) => open(collection.name)}
          include={include}
          actions={
            canWrite && api ? (
              <Button size="sm" onClick={() => setCreating(true)} data-action="new-collection">
                <Plus size={14} aria-hidden="true" />
                {t('newCollection')}
              </Button>
            ) : undefined
          }
        />
      </div>
      {creating && api ? (
        <NewCollectionDialog
          api={api}
          taken={shown.map((collection) => collection.name)}
          onClose={() => setCreating(false)}
          onCreated={(created) => {
            setCreating(false);
            toast.success(msg('vectors.page.created', { name: created.name }));
            void fetchCollections(workspaceId);
            open(created.name);
          }}
        />
      ) : null}
    </div>
  );
}
