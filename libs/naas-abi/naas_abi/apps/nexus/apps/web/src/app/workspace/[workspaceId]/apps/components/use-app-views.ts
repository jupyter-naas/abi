'use client';

import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import {
  useDatabaseViews,
  type DatabaseViewsApi,
  type DatabaseViewsOptions,
} from '@/components/database-view/use-database-views';
import { DEFAULT_VISIBLE, PROPERTY_KEYS, VIEW_TYPES, type PropertyKey, type ViewType } from './types';

/**
 * App views live in localStorage, per workspace (see `useDatabaseViews`).
 * The storage key predates the shared hook and is kept so saved views survive.
 * ``viewTypeLabels`` names a new view (the person renames it as they like): in their language.
 */
export function appViewsOptions(
  viewTypeLabels: Record<ViewType, string>,
): DatabaseViewsOptions<PropertyKey, ViewType> {
  const options: DatabaseViewsOptions<PropertyKey, ViewType> = {
    storagePrefix: 'nexus.apps.views',
    viewTypeLabels,
    propertyKeys: PROPERTY_KEYS,
    titleKey: 'name',
    createView: (type, name) => ({
      name,
      type,
      visible: [...DEFAULT_VISIBLE[type]],
      filters: [],
      sort: null,
      groupBy: type === 'board' ? 'module' : null,
    }),
    defaultViews: () => [options.createView('gallery', viewTypeLabels.gallery)],
  };
  return options;
}

export type AppViewsApi = DatabaseViewsApi<PropertyKey, ViewType>;

export function useAppViews(workspaceId: string | null): AppViewsApi {
  const t = useTranslations('apps.viewTypes');
  // Stable while the language stays: `useDatabaseViews` reloads the saved views when it changes.
  const options = useMemo(
    () => appViewsOptions(Object.fromEntries(VIEW_TYPES.map((type) => [type, t(type)])) as Record<ViewType, string>),
    [t],
  );
  return useDatabaseViews(workspaceId, options);
}
