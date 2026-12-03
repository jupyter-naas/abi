'use client';

/**
 * Vectors in the sidebar: All collections (the page), its "All models" and "All dimensions"
 * filters (they narrow this list and the page alike, `useVectorsStore`), a search, then the
 * collections grouped by embedding model (the models A to Z, "No model" last), each group A to Z
 * with their number of vectors. A row opens its collection.
 */
import React, { useEffect, useMemo } from 'react';
import { Boxes, LayoutGrid, Search } from 'lucide-react';
import { usePathname, useRouter } from 'next/navigation';
import { cn } from '@/lib/utils';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { MenuSelect } from '@/components/database-view/primitives';
import {
  filterCollections,
  formatCount,
  groupByModel,
  matchesModelDimension,
  modelDimensionOptions,
  NO_MODEL,
  NO_MODEL_CHOICE,
} from '@/components/vectors/vectors-model';
import { useVectorsStore } from '@/stores/vectors';
import { useWorkspaceStore } from '@/stores/workspace';
import { CollapsibleSection } from '@/components/shell/sidebar/collapsible-section';
import { getWorkspacePath } from '@/components/shell/sidebar/utils';
import { parseVectorsRoute, vectorsCatalogPath, vectorsCollectionPath } from '../lib/vectors-route';
import './vectors-section.css';

export function VectorsCollectionList({ dense }: { dense?: boolean }) {
  const router = useRouter();
  const pathname = usePathname();
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const { collection: active } = parseVectorsRoute(pathname);
  const collections = useVectorsStore((s) => s.collections);
  const listedFor = useVectorsStore((s) => s.workspaceId);
  const loading = useVectorsStore((s) => s.loading);
  const error = useVectorsStore((s) => s.error);
  const query = useVectorsStore((s) => s.searchQuery);
  const setSearchQuery = useVectorsStore((s) => s.setSearchQuery);
  const modelDimension = useVectorsStore((s) => s.modelDimension);
  const setModelDimension = useVectorsStore((s) => s.setModelDimension);
  const fetchCollections = useVectorsStore((s) => s.fetchCollections);

  useEffect(() => {
    if (workspaceId) void fetchCollections(workspaceId);
  }, [workspaceId, fetchCollections]);

  const mine = useMemo(() => (listedFor === workspaceId ? collections : []), [listedFor, workspaceId, collections]);
  const options = useMemo(() => modelDimensionOptions(mine), [mine]);
  const shown = useMemo(
    () => filterCollections(mine, query).filter((c) => matchesModelDimension(c, modelDimension)),
    [mine, query, modelDimension],
  );
  const groups = useMemo(() => groupByModel(shown), [shown]);

  let body: React.ReactNode;
  if (loading && mine.length === 0) body = <p className="vectors-section-empty">Loading collections…</p>;
  else if (error) body = <p className="vectors-section-empty">{error}</p>;
  else if (mine.length === 0) body = <p className="vectors-section-empty">No collections yet</p>;
  else if (shown.length === 0) body = <p className="vectors-section-empty">No collection matches</p>;
  else
    body = (
      <div className="vectors-section-list">
        {groups.map((group) => (
          <div key={group.label} className="vectors-section-group" data-model-group={group.label}>
            <p className="vectors-section-label" title={group.label}>
              {group.label}
            </p>
            {group.collections.map((collection) => {
          const current = active === collection.name;
          return (
            <button
              key={collection.name}
              type="button"
              data-collection-row={collection.name}
              onClick={() => router.push(vectorsCollectionPath(workspaceId, collection.name))}
              className={cn(
                'vectors-section-row',
                current && 'vectors-section-row--active',
                dense && 'vectors-section-row--dense',
              )}
              aria-current={current ? 'page' : undefined}
            >
              <Boxes size={14} className="vectors-section-row__icon" aria-hidden="true" />
              <span className="vectors-section-row__label">{collection.name}</span>
              <span className="vectors-section-row__count" title="Vectors">
                {formatCount(collection.vectors)}
              </span>
            </button>
          );
            })}
          </div>
        ))}
      </div>
    );

  return (
    <>
      <button
        type="button"
        className="shell-sidebar-home"
        aria-current={!active ? 'page' : undefined}
        onClick={() => router.push(vectorsCatalogPath(workspaceId))}
      >
        <LayoutGrid size={14} aria-hidden="true" />
        <span>All collections</span>
      </button>
      {mine.length > 0 && (
        <div className="vectors-section-filters">
          <MenuSelect value={modelDimension.model} onChange={(model) => setModelDimension({ model })}>
            <option value="">All models</option>
            {options.models.map((model) => (
              <option key={model} value={model}>
                {model}
              </option>
            ))}
            {options.noModel ? <option value={NO_MODEL_CHOICE}>{NO_MODEL}</option> : null}
          </MenuSelect>
          <MenuSelect value={modelDimension.dimension} onChange={(dimension) => setModelDimension({ dimension })}>
            <option value="">All dimensions</option>
            {options.dimensions.map((dimension) => (
              <option key={dimension} value={String(dimension)}>
                {formatCount(dimension)}
              </option>
            ))}
          </MenuSelect>
        </div>
      )}
      {mine.length > 0 && (
        <div className="px-2 pb-2 pt-2">
          <label className="relative block">
            <Search size={13} className="absolute left-2 top-2.5 text-muted-foreground" />
            <input
              aria-label="Search collections"
              placeholder="Search collections…"
              value={query}
              onChange={(event) => setSearchQuery(event.target.value)}
              className="w-full rounded-md border bg-background py-2 pl-7 pr-2 text-xs"
            />
          </label>
        </div>
      )}
      {body}
    </>
  );
}

export function VectorsSection({ collapsed, detailOnly }: { collapsed: boolean; detailOnly?: boolean }) {
  const router = useRouter();
  const isMobile = useIsMobile();
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  return (
    <CollapsibleSection
      id="vectors"
      icon={<Boxes size={18} />}
      label="Vectors"
      description="Vector collections: inspect and search embeddings"
      href={getWorkspacePath(workspaceId, '/vectors')}
      collapsed={collapsed}
      detailOnly={detailOnly}
      onNavigate={() => router.push(vectorsCatalogPath(workspaceId))}
    >
      <VectorsCollectionList dense={isMobile && !!detailOnly} />
    </CollapsibleSection>
  );
}
