'use client';

/**
 * The Vectors page, one component for both pages (the Datasets pattern): the workspace feature
 * (`/workspace/{id}/vectors`, the collections it shows) and Platform Settings › Data › Vector
 * store (every collection, #1723). The page gives the collections, where a card leads and the
 * New collection button (owners and admins only, the page decides).
 *
 * A title, a subtitle and the badge "N collections", then the collections as a database
 * (Gallery, Table, List; views saved per workspace). No KPIs here: a collection's are on its page.
 */
import type { ReactNode } from 'react';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { Loading } from '@/components/ui/spinner';
import { CollectionsDatabase } from './collections-database';
import { plural } from './vectors-model';
import type { VectorCollection, VectorsScope } from './vectors-types';
import { VectorsIcon } from './vectors-icon';
import './vectors.css';

const DESCRIPTION: Record<VectorsScope, string> = {
  workspace: 'Vector collections: embeddings to inspect and search',
  platform: 'Every collection of the vector store',
};

export interface VectorsDashboardProps {
  scope: VectorsScope;
  collections: VectorCollection[];
  loading?: boolean;
  error?: string | null;
  /** Where the database's views are saved (a workspace's); none shows the default views. */
  workspaceId?: string | null;
  /** A collection's Placement ("This workspace", "Platform", …). */
  placementOf: (collection: VectorCollection) => string;
  onOpen: (collection: VectorCollection) => void;
  title?: ReactNode;
  description?: ReactNode;
  /** Top-right of the header: New collection, for whoever may create one. */
  actions?: ReactNode;
  /** The collections the database shows (a workspace: the sidebar's model and dimension). */
  include?: (collection: VectorCollection) => boolean;
}

export function VectorsDashboard({
  scope,
  collections,
  loading = false,
  error = null,
  workspaceId = null,
  placementOf,
  onOpen,
  title,
  description,
  actions,
  include,
}: VectorsDashboardProps) {
  const waiting = loading && collections.length === 0;
  let body: ReactNode;
  if (waiting) body = <Loading label="Loading collections…" />;
  else if (collections.length === 0)
    body = error ? null : (
      <EmptyState
        framed
        icon={<VectorsIcon size={20} />}
        title="No vector collections yet"
        description={
          scope === 'workspace'
            ? 'Files indexed in a conversation, and the collections created here, show up here.'
            : 'The vector store holds no collection.'
        }
      />
    );
  else
    body = (
      <CollectionsDatabase
        workspaceId={workspaceId}
        collections={collections}
        placementOf={placementOf}
        onOpen={onOpen}
        // A workspace's Vectors sidebar holds "All models" and "All dimensions"; the platform's page has none.
        barFilters={scope === 'platform'}
        include={include}
      />
    );

  return (
    <div className="vectors-dashboard" data-scope={scope}>
      <PageHeader
        title={title ?? 'Vectors'}
        description={description ?? DESCRIPTION[scope]}
        badge={waiting ? undefined : plural(collections.length, 'collection')}
        actions={actions}
      />
      {error ? <Notice tone="error">{error}</Notice> : null}
      {body}
    </div>
  );
}
