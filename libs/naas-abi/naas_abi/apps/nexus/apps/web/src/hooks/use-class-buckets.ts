'use client';

import { useEffect, useMemo } from 'react';
import { useOntologyStore } from '@/stores/ontology';
import { useOntologyDictionaryStore } from '@/stores/ontology-dictionary';
import type { ExplorerClass } from '@/lib/graph-explorer';
import { classBucketResolver } from '@/lib/graph-explorer-page';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';

const NONE: DictionaryTerm[] = [];

/**
 * The workspace dictionary, read once for the Ontology page and the Knowledge graph alike:
 * a graph's classes reach their BFO bucket through it. None on the platform.
 */
export function useWorkspaceDictionary(workspaceId: string | null, enabled = true) {
  const load = useOntologyDictionaryStore((state) => state.load);
  const owner = useOntologyDictionaryStore((state) => state.workspaceId);
  const terms = useOntologyDictionaryStore((state) => state.terms);
  const loading = useOntologyDictionaryStore((state) => state.loading);
  // The Ontology page's revision: going from one page to the other reads it once.
  const revision = useOntologyStore((state) => state.graphRefreshTrigger);
  useEffect(() => {
    if (workspaceId && enabled) void load(workspaceId, revision);
  }, [workspaceId, enabled, load, revision]);
  const ready = !!workspaceId && owner === workspaceId;
  return { terms: ready ? terms : NONE, loading: !!workspaceId && enabled && (!ready || loading) };
}

/** A class's BFO bucket, through the dictionary and the graph catalog's superclasses. */
export function useClassBuckets(workspaceId: string | null, classes: ExplorerClass[]) {
  const dictionary = useWorkspaceDictionary(workspaceId);
  const bucketOf = useMemo(() => classBucketResolver(classes, dictionary.terms), [classes, dictionary.terms]);
  return { bucketOf, dictionary: dictionary.terms, loading: dictionary.loading };
}
