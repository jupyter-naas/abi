import type { MetadataRoute } from 'next';
import { nexusInternalApiBase } from '@/lib/internal-api';
import { buildManifest, type TenantManifestBranding } from '@/lib/web-app-manifest';

// Like the root layout's tenant read: an API that hangs must not hold the manifest.
const TENANT_FETCH_TIMEOUT_MS = 2000;

async function fetchTenant(): Promise<TenantManifestBranding | null> {
  try {
    const res = await fetch(`${nexusInternalApiBase()}/api/tenant`, {
      next: { revalidate: 60 },
      signal: AbortSignal.timeout(TENANT_FETCH_TIMEOUT_MS),
    });
    return res.ok ? ((await res.json()) as TenantManifestBranding) : null;
  } catch {
    return null;
  }
}

/**
 * "Add to Home Screen" opens Nexus full screen, like an app (#2094, D4). Served at
 * `/manifest.webmanifest` and linked from every page by Next.
 */
export default async function manifest(): Promise<MetadataRoute.Manifest> {
  return buildManifest(await fetchTenant());
}
