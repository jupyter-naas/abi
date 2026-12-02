import { buildManifest, type TenantForManifest } from '@/lib/web-manifest';

export const runtime = 'nodejs';
// Read the tenant at request time (its branding changes without a rebuild); the
// fetch below is cached for a minute, as the root layout's.
export const dynamic = 'force-dynamic';

async function fetchTenant(): Promise<TenantForManifest | null> {
  const apiBase =
    process.env.NEXUS_INTERNAL_API_URL ||
    process.env.NEXUS_API_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    'http://localhost:9879';
  try {
    const res = await fetch(`${apiBase}/api/tenant`, { next: { revalidate: 60 } });
    if (!res.ok) return null;
    return (await res.json()) as TenantForManifest;
  } catch {
    return null;
  }
}

export async function GET() {
  const manifest = buildManifest(await fetchTenant());
  return new Response(JSON.stringify(manifest), {
    headers: {
      'Content-Type': 'application/manifest+json; charset=utf-8',
      'Cache-Control': 'public, max-age=300',
    },
  });
}
