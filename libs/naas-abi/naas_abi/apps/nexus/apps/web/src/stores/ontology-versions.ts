'use client';

import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { createDeferredStorage } from '@/lib/deferred-storage';
import type { OntologyVersionEvent } from '@/lib/ontology-history';

/**
 * Which ontologies changed since this browser last opened them (#2200): the side list marks
 * them with a dot. `latest` is what the server tells (the answer to `follow_ontologies`, then
 * each `ontology.version`); `seen` is the version last opened here, kept in the browser. An
 * ontology first heard of counts as seen; a version saved by the person, or heard while the
 * ontology is open, too.
 */
interface OntologyVersionsState {
  seen: Record<string, number>;
  latest: Record<string, number>;
  open: string | null;
  /** The latest version of each ontology the workspace reads, as `follow_ontologies` answers. */
  followed: (versions: Record<string, number>) => void;
  /** A version saved, by `me` or someone else. */
  heard: (event: OntologyVersionEvent, me: string | null) => void;
  /** The ontology open on the page (null: none): seen, and every later version while open. */
  opened: (ontology: string | null) => void;
}

const higher = (a: number | undefined, b: number) => (a === undefined || b > a ? b : a);

export const useOntologyVersions = create<OntologyVersionsState>()(
  persist(
    (set) => ({
      seen: {},
      latest: {},
      open: null,
      followed: (versions) => set((state) => {
        const seen = { ...state.seen };
        for (const [ontology, number] of Object.entries(versions)) {
          if (seen[ontology] === undefined || ontology === state.open) seen[ontology] = number;
        }
        return { latest: { ...state.latest, ...versions }, seen };
      }),
      heard: (event, me) => set((state) => {
        const { ontology, version } = event;
        if (!ontology || typeof version !== 'number') return state;
        const latest = { ...state.latest, [ontology]: higher(state.latest[ontology], version) };
        const known = state.seen[ontology];
        const mine = !!me && event.author_id === me;
        const seen = mine || ontology === state.open
          ? { ...state.seen, [ontology]: higher(known, version) }
          : known === undefined ? { ...state.seen, [ontology]: version - 1 } : state.seen;
        return { latest, seen };
      }),
      opened: (ontology) => set((state) => {
        const number = ontology ? state.latest[ontology] : undefined;
        if (!ontology || number === undefined) return { open: ontology };
        return { open: ontology, seen: { ...state.seen, [ontology]: number } };
      }),
    }),
    {
      name: 'nexus-ontology-versions',
      storage: createDeferredStorage(),
      partialize: (state) => ({ seen: state.seen }),
    },
  ),
);

/** True when `ontology` has a version this browser has not opened. */
export function changedSince(state: Pick<OntologyVersionsState, 'seen' | 'latest'>, ontology: string): boolean {
  const latest = state.latest[ontology];
  const seen = state.seen[ontology];
  return latest !== undefined && seen !== undefined && latest > seen;
}
