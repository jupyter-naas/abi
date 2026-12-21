'use client';

import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { createAppsSchema, type AppsSchema } from './types';

/** The Apps database in the page's language (property names, the Source values). */
export function useAppsSchema(): AppsSchema {
  const tProperties = useTranslations('apps.properties');
  const tSources = useTranslations('apps.sources');
  return useMemo(
    () => createAppsSchema({ property: (key) => tProperties(key), source: (source) => tSources(source) }),
    [tProperties, tSources],
  );
}
