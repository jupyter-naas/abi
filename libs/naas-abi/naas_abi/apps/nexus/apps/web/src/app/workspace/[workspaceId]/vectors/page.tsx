'use client';

/**
 * `/workspace/{id}/vectors`: the collections, or one of them with `?collection={name}`
 * (`lib/vectors-route.ts`).
 */
import { useSearchParams } from 'next/navigation';
import VectorsCatalog from './vectors';
import VectorCollection from './vector-collection';
import { COLLECTION_PARAM } from './lib/vectors-route';

export default function VectorsPage() {
  const collection = useSearchParams()?.get(COLLECTION_PARAM)?.trim();
  return collection ? <VectorCollection key={collection} name={collection} /> : <VectorsCatalog />;
}
