'use client';

/**
 * A graph's logo, as an instance's: a URL (an upload's too) or a path in the storage, held
 * by the graph in the Nexus graph (`nexus:logo`, `nexus:logo_path`). Its heading shows it;
 * a writer changes it there (Upload, URL, Storage path).
 */
import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { GraphStar } from 'lucide-react';
import { ImageSquare } from '@/components/image-square';
import { getApiUrl } from '@/lib/config';
import { uploadObjectImage } from '@/lib/image-square';
import { browserInstanceImageSrc } from '@/lib/instance-image';
import { authFetch } from '@/stores/auth';

/** `logo_src`: the URL as the browser loads it (a module asset, an upload: from the API). */
export type GraphLogoValue = { logo: string | null; logo_path: string | null; logo_src?: string | null };

/** The answer's JSON; a failure throws the API's `detail` (shown as received), else `fallback`. */
async function readJson<T>(response: Response, fallback: string): Promise<T> {
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === 'string' ? data.detail : fallback);
  }
  return (await response.json()) as T;
}

/** The graph's logo, the image to show for it, and how to change it. */
export function useGraphLogo(workspaceId: string | null, graphUri: string) {
  const t = useTranslations('graph.logo');
  const failed = t('failed');
  const [logo, setLogo] = useState<GraphLogoValue | null>(null);
  const [pathSrc, setPathSrc] = useState<{ path: string; url: string } | null>(null);
  useEffect(() => {
    setLogo(null);
    if (!workspaceId) return;
    let active = true;
    const params = new URLSearchParams({ workspace_id: workspaceId, graph_uri: graphUri });
    authFetch(`${getApiUrl()}/api/graph/logo?${params}`)
      .then((response) => readJson<GraphLogoValue>(response, failed))
      .then((data) => active && setLogo(data))
      .catch(() => active && setLogo({ logo: null, logo_path: null, logo_src: null }));
    return () => {
      active = false;
    };
  }, [workspaceId, graphUri, failed]);
  // A storage path is served by the graph that holds it.
  const path = logo?.logo_path ?? null;
  useEffect(() => {
    if (!workspaceId || !path) return;
    let active = true;
    let url = '';
    const params = new URLSearchParams({ workspace_id: workspaceId, graph_uri: graphUri });
    authFetch(`${getApiUrl()}/api/graph/logo/image?${params}`)
      .then(async (response) => {
        if (!active || !response.ok || !(response.headers.get('content-type') || '').startsWith('image/')) return;
        url = URL.createObjectURL(await response.blob());
        if (active) setPathSrc({ path, url });
      })
      .catch(() => undefined);
    return () => {
      active = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [workspaceId, graphUri, path]);
  const save = async (kind: 'url' | 'path' | null, value = '') => {
    if (!workspaceId) return;
    const response = await authFetch(`${getApiUrl()}/api/graph/logo`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ workspace_id: workspaceId, graph_uri: graphUri, kind, value }),
    });
    setLogo(await readJson<GraphLogoValue>(response, failed));
  };
  const src =
    browserInstanceImageSrc(logo?.logo_src ?? logo?.logo) || (path && pathSrc?.path === path ? pathSrc.url : null);
  return { logo, src, save };
}

/** The image a graph's logo shows: its URL as the browser loads it, or its storage path's
 *  file as the graph serves it (a workspace's graph); none without a logo. */
export function graphLogoSrc(
  workspaceId: string | null,
  graphUri: string,
  /** The logo URL as the API gives it to load (`logo_src`), else as stored. */
  logo: string | null | undefined,
  logoPath: string | null | undefined,
): string | undefined {
  const url = browserInstanceImageSrc(logo);
  if (url) return url;
  if (!logoPath || !workspaceId) return undefined;
  const params = new URLSearchParams({ workspace_id: workspaceId, graph_uri: graphUri });
  return `${getApiUrl()}/api/graph/logo/image?${params}`;
}

/** A graph's logo as a small mark (a gallery card, a table row): its icon when it has
 *  none or the image does not load. */
export function GraphLogoMark({ src, label, size }: { src: string | undefined; label: string; size: number }) {
  const t = useTranslations('graph.logo');
  const [failed, setFailed] = useState<string | null>(null);
  // No logo: the graph icon, at an icon's size in its tile.
  if (!src || failed === src) return <GraphStar size={Math.min(size, 20)} aria-hidden="true" />;
  return (
    // eslint-disable-next-line @next/next/no-img-element -- a logo of any origin, as ImageSquare shows it
    <img
      src={src}
      alt={t('alt', { name: label })}
      width={size}
      height={size}
      className="graph-logo-mark"
      data-graph-logo-mark=""
      loading="lazy"
      onError={() => setFailed(src)}
    />
  );
}

/** The graph's logo in its heading: its icon until it has one; a writer clicks it to change it. */
export function GraphLogo({
  workspaceId,
  label,
  canWrite,
  logo,
}: {
  workspaceId: string | null;
  label: string;
  canWrite: boolean;
  logo: ReturnType<typeof useGraphLogo>;
}) {
  const t = useTranslations('graph.logo');
  return (
    <div className="graph-heading-logo" data-graph-logo={logo.logo?.logo ? 'url' : logo.logo?.logo_path ? 'path' : 'none'}>
      <ImageSquare
        src={logo.src}
        alt={t('alt', { name: label })}
        label={label}
        fallback={<GraphStar size={28} className="ontology-page-title-icon" aria-hidden />}
        currentPath={logo.logo?.logo_path ?? null}
        sources={['upload', 'url', 'path']}
        description={t('description')}
        disabled={!canWrite}
        disabledReason={t('disabled')}
        onCommit={workspaceId ? (value) => logo.save(value ? 'url' : null, value ?? '') : undefined}
        onCommitPath={workspaceId ? (path) => logo.save('path', path) : undefined}
        onUpload={workspaceId ? (file) => uploadObjectImage(workspaceId, file) : undefined}
      />
    </div>
  );
}
