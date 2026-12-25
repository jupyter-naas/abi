'use client';

/** Find an individual of the graph by its label or IRI (the server's search, 10 at a time). */
import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import type { ExplorerRead } from '@/lib/graph-explorer';
import type { ReadIndividual } from '@/lib/graph-exploration';

/** One Explorer read of the graph on screen. */
export type ReadExplorer = <T>(kind: ExplorerRead, body: Record<string, unknown>, signal: AbortSignal) => Promise<T>;

/** The individuals matching `text`; null until two characters are typed. */
export function useIndividualHits(read: ReadExplorer, text: string): { hits: ReadIndividual[] | null; busy: boolean } {
  const [hits, setHits] = useState<ReadIndividual[] | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const needle = text.trim();
    if (needle.length < 2) {
      setHits(null);
      return;
    }
    const controller = new AbortController();
    const id = window.setTimeout(() => {
      setBusy(true);
      read<{ items: ReadIndividual[] }>('instances', { class_uris: [], search: needle, offset: 0, limit: 10 }, controller.signal)
        .then((page) => setHits(page.items))
        .catch(() => {
          if (!controller.signal.aborted) setHits([]);
        })
        .finally(() => {
          if (!controller.signal.aborted) setBusy(false);
        });
    }, 300);
    return () => {
      controller.abort();
      window.clearTimeout(id);
    };
  }, [text, read]);
  return { hits, busy };
}

export function IndividualHits({ hits, busy, onPick }: { hits: ReadIndividual[]; busy: boolean; onPick: (item: ReadIndividual) => void }) {
  const t = useTranslations('graph.exploreMode');
  const tc = useTranslations('common');
  return (
    <ul className="graph-workspace-hits" role="listbox" aria-label={t('instancesFound')}>
      {busy && !hits.length ? <li className="graph-browser-muted">{tc('searching')}</li> : null}
      {!busy && !hits.length ? <li className="graph-browser-muted">{t('noMatch')}</li> : null}
      {hits.map((item) => (
        <li key={item.uri}>
          <button type="button" role="option" aria-selected={false} onClick={() => onPick(item)}>
            <strong>{item.label || item.uri}</strong>
            <span>{item.class_label}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}
