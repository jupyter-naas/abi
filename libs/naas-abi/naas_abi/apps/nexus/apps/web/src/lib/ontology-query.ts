import { useWorkspaceStore } from '@/stores/workspace';
import { msg, UserError } from '@/i18n/message';

export function ontologyApiParams(
  extra: Record<string, string | null | undefined> = {},
): URLSearchParams {
  const params = new URLSearchParams();
  const workspaceId = useWorkspaceStore.getState().currentWorkspaceId;
  if (!workspaceId) throw new UserError(msg('shell.sidebar.ontology.noWorkspace'));
  for (const [key, value] of Object.entries(extra)) {
    if (value) {
      params.set(key, value);
    }
  }
  params.set('workspace_id', workspaceId);
  return params;
}

export function ontologyApiQuery(
  extra: Record<string, string | null | undefined> = {},
): string {
  const encoded = ontologyApiParams(extra).toString();
  return encoded ? `?${encoded}` : '';
}
