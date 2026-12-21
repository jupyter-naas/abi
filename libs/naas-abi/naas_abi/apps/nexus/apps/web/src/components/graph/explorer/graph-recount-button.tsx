'use client';

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Spinner } from '@/components/ui/spinner';
import { getApiUrl } from '@/lib/config';
import { explorerRequest, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { authFetch } from '@/stores/auth';

/** Counts one graph again now: its triples, individuals, classes and relationships, and its
 *  search index. A write through the triple store counts its graph itself; this is for what
 *  reached the store another way (a SPARQL update, the store directly). */
export function GraphRecountButton({ target, graphUri }: { target: KnowledgeGraphTarget; graphUri: string }) {
  const t = useTranslations('graph.recount');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const recount = async () => {
    setBusy(true);
    setError(null);
    try {
      const { endpoint, body } = explorerRequest(target, 'recount', { graph_uri: graphUri });
      const response = await authFetch(`${getApiUrl()}/api/graph/${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!response.ok) throw new Error(String(response.status));
      // The page reads its figures again.
      window.dispatchEvent(new Event('graph-cache-refresh'));
    } catch {
      setError(t('failed'));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      {error ? (
        <span className="text-xs text-destructive" role="alert">
          {error}
        </span>
      ) : null}
      <Button
        variant="secondary"
        size="sm"
        onClick={() => void recount()}
        disabled={busy}
        title={t('title')}
        data-action="recount-graph"
      >
        {busy ? <Spinner size={14} /> : <RefreshCw size={14} aria-hidden="true" />}
        {t('label')}
      </Button>
    </>
  );
}
