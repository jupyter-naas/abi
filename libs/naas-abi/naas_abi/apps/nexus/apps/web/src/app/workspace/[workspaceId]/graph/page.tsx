import { redirect } from 'next/navigation';
import { graphHomePath } from './redirect';

/** src/middleware.ts redirects `/graph` before it renders (#2231); this covers a request it let through. */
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
