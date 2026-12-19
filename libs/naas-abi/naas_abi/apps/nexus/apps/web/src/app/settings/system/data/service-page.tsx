'use client';

import { Suspense, useEffect } from 'react';
import dynamic from 'next/dynamic';
import { notFound, useSearchParams } from 'next/navigation';
import { Loading } from '@/components/ui/spinner';
import { serviceForPage, type ServicePageSection } from '../../lib/service-pages';

// The browser and its service views load on first open, as the heavier System views do.
const DataExplorer = dynamic(() => import('./explorer').then((m) => m.DataExplorer), { ssr: false, loading: () => <Loading /> });
const PlatformDatasetsDashboard = dynamic(
  () => import('./services/dataset-dashboard').then((m) => m.PlatformDatasetsDashboard),
  { ssr: false, loading: () => <Loading /> },
);
const PlatformKnowledgeGraph = dynamic(
  () => import('./services/knowledge-graph-dashboard').then((m) => m.PlatformKnowledgeGraph),
  { ssr: false, loading: () => <Loading /> },
);
const PlatformVectors = dynamic(() => import('./services/vectors-dashboard').then((m) => m.PlatformVectors), {
  ssr: false,
  loading: () => <Loading />,
});
const PlatformDatasetTable = dynamic(
  () => import('./services/dataset-dashboard').then((m) => m.PlatformDatasetTable),
  { ssr: false, loading: () => <Loading /> },
);

/** True when the URL asks for the data browser (`?in=`, `?item=`, `?browse=1`), not a dashboard. */
export function wantsBrowser(params: URLSearchParams): boolean {
  return params.has('in') || params.has('item') || params.get('browse') === '1';
}

/** Datasets: the shared dashboard and table page (the workspace feature's), the browser for changes. */
function DatasetsServicePage({ service }: { service: string }) {
  const params = useSearchParams();
  if (wantsBrowser(new URLSearchParams(params.toString()))) return <DataExplorer key={service} service={service} />;
  const namespace = params.get('namespace');
  const table = params.get('table');
  if (namespace && table) return <PlatformDatasetTable namespace={namespace} table={table} />;
  return <PlatformDatasetsDashboard />;
}

/** The Knowledge graph: the workspace feature's page over every graph, the browser for raw changes. */
function KnowledgeGraphServicePage({ service }: { service: string }) {
  const params = useSearchParams();
  if (wantsBrowser(new URLSearchParams(params.toString()))) return <DataExplorer key={service} service={service} />;
  return <PlatformKnowledgeGraph />;
}

/** The Vector store: the workspace's Vectors pages over every collection, the browser for raw changes. */
function VectorsServicePage({ service }: { service: string }) {
  const params = useSearchParams();
  if (wantsBrowser(new URLSearchParams(params.toString()))) return <DataExplorer key={service} service={service} />;
  return <PlatformVectors />;
}

/** A kernel service's page: its data browser, or the feature page Datasets, graphs and vectors share. */
export function ServicePage({ service }: { service: string }) {
  // The service's own view loads beside the browser, not after it (the registry is
  // imported here too, so it stays out of the page's first load).
  useEffect(() => {
    import('./services/registry').then((r) => r.loadServiceView(service)).catch(() => undefined);
  }, [service]);
  return (
    <Suspense fallback={<Loading />}>
      {service === 'dataset' ? (
        <DatasetsServicePage service={service} />
      ) : service === 'triple_store' ? (
        <KnowledgeGraphServicePage service={service} />
      ) : service === 'vector_store' ? (
        <VectorsServicePage service={service} />
      ) : (
        <DataExplorer key={service} service={service} />
      )}
    </Suspense>
  );
}

/** The page of `/settings/<section>/<slug>`, or a 404 when no service has that page. */
export function SectionServicePage({ section, slug }: { section: ServicePageSection; slug: string }) {
  const service = serviceForPage(section, slug);
  if (!service) notFound();
  return <ServicePage service={service} />;
}
