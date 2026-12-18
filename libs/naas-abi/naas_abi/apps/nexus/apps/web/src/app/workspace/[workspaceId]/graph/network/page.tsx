import { redirect } from 'next/navigation';

/**
 * The Network page is gone: the Knowledge Graph explorer replaced it. Its old URL (a
 * bookmark, a tab's remembered last page, a link in an older chat answer) opens the
 * explorer, query kept: `class` is the class the explorer opens too.
 */
export default async function GraphNetworkRedirect({
  params,
  searchParams,
}: {
  params: Promise<{ workspaceId: string }>;
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { workspaceId } = await params;
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries((await searchParams) ?? {})) {
    for (const item of Array.isArray(value) ? value : value === undefined ? [] : [value]) {
      query.append(key, item);
    }
  }
  const rest = query.toString();
  redirect(`/workspace/${workspaceId}/graph/explorer${rest ? `?${rest}` : ''}`);
}
