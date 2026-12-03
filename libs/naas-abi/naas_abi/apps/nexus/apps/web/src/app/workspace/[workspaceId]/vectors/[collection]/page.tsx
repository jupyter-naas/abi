'use client';

/**
 * A first-version collection URL, `/vectors/{name}?tab=…`: replaced by its place now,
 * `/vectors?collection={name}&tab=…` (`lib/vectors-route.ts`).
 */
import { useEffect } from 'react';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { TAB_PARAM, vectorsCollectionPath } from '../lib/vectors-route';

function param(value: string | string[] | undefined): string {
  if (typeof value !== 'string') return '';
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

export default function LegacyVectorCollection() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const workspaceId = param(params?.workspaceId) || null;
  const name = param(params?.collection);
  const tab = searchParams?.get(TAB_PARAM) ?? null;

  useEffect(() => {
    if (name) router.replace(vectorsCollectionPath(workspaceId, name, tab));
  }, [router, workspaceId, name, tab]);
  return null;
}
