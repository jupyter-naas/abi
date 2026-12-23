import { redirect } from 'next/navigation';
import { graphHomePath } from './redirect';

/** Fallback: src/middleware.ts redirects `/graph` first (#2231). */
export default async function GraphPage({
  params,
  searchParams,
}: {
  params: Promise<{ workspaceId: string }>;
  searchParams?: Promise<{ view?: string }>;
}) {
  const { workspaceId } = await params;
  redirect(graphHomePath(`/workspace/${workspaceId}/graph`, (await searchParams)?.view));
}
