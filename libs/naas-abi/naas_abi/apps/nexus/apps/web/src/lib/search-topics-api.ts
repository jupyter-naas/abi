/** HTTP client for `/api/search/topics` (see `search-topics.ts` for the types). */
import { getApiUrl } from '@/lib/config';
import { msg, type Text } from '@/i18n/message';
import { authFetch } from '@/stores/auth';
import { SEARCH_SOURCE_IDS } from '@/lib/search-scopes';
import type { PreviewResult, QueryRole, RoleContract, SearchTopic, TopicDetail, TopicResults } from '@/lib/search-topics';

/** The most source changes one write of the offer takes (the API's `SearchSourcesBody`). */
export const SCOPE_CHANGES_MAX = 50;

/**
 * A refused request: `message` is the API's `detail` when it gave one, else the status (`HTTP 500`);
 * `text` is what to show a person (the detail as said, else a message of the catalog).
 */
export class TopicApiError extends Error {
  constructor(message: string, readonly status: number, readonly errors: string[] = [], readonly detail = true) {
    super(message);
  }

  get text(): Text {
    return this.detail ? this.message : msg('search.api.requestFailed', { status: this.status });
  }
}

/** The error of a refused request, from its body's `detail`. */
function refused(detail: unknown, status: number): TopicApiError {
  return typeof detail === 'string' && detail
    ? new TopicApiError(detail, status)
    : new TopicApiError(`HTTP ${status}`, status, [], false);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await authFetch(`${getApiUrl()}/api/search/topics${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: unknown } | null;
    const detail = body?.detail;
    if (detail && typeof detail === 'object' && Array.isArray((detail as { errors?: unknown }).errors)) {
      const errors = (detail as { errors: string[] }).errors;
      throw new TopicApiError(errors.join('\n'), response.status, errors);
    }
    throw refused(detail, response.status);
  }
  return response.json() as Promise<T>;
}

const ws = (workspaceId: string) => `workspace_id=${encodeURIComponent(workspaceId)}`;

export const topicsApi = {
  list: (workspaceId: string) =>
    request<{ topics: SearchTopic[]; disabled_scopes?: string[]; can_edit: boolean }>(`?${ws(workspaceId)}`),
  /**
   * Offer or stop offering a source of the search, a feature or a web engine ("web.<engine>"):
   * a section of the workspace's offer ("<W> access"), written as the caller. IAM refuses a
   * source beyond the organization's offer, or one the caller does not hold. Answers the
   * sources the workspace no longer offers.
   */
  setScopeEnabled: (workspaceId: string, scopeId: string, enabled: boolean, policyId?: string | null) =>
    topicsApi.setScopesEnabled(workspaceId, { [scopeId]: enabled }, policyId),
  /**
   * Several sources in one write (#2064): the API takes up to `SCOPE_CHANGES_MAX` changes at once.
   * Answers the sources the workspace no longer offers, after the write.
   */
  setScopesEnabled: async (workspaceId: string, changes: Record<string, boolean>, policyId?: string | null) => {
    // `?policy=`: another policy of the workspace, picked atop the page.
    const policy = policyId ? `?policy=${encodeURIComponent(policyId)}` : '';
    const response = await authFetch(
      `${getApiUrl()}/api/workspaces/${encodeURIComponent(workspaceId)}/offer/search-sources${policy}`,
      {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ changes }),
      },
    );
    if (!response.ok) {
      const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
      throw refused(body?.detail, response.status);
    }
    const state = (await response.json()) as { offered?: { search_sources?: string[] } };
    const offered = new Set(state.offered?.search_sources ?? []);
    return { disabled_scopes: SEARCH_SOURCE_IDS.filter((id) => !offered.has(id)) };
  },
  contract: () => request<Record<QueryRole, RoleContract>>('/contract'),
  results: (workspaceId: string, topicId: string, q: string, offset = 0, limit = 30) =>
    request<TopicResults>(
      `/${encodeURIComponent(topicId)}/results?${ws(workspaceId)}&${new URLSearchParams({ q, offset: String(offset), limit: String(limit) })}`,
    ),
  detail: (workspaceId: string, topicId: string, uri: string) =>
    request<TopicDetail>(`/${encodeURIComponent(topicId)}/detail?${ws(workspaceId)}&${new URLSearchParams({ uri })}`),
  /** Retire the workspace's cached search responses (kept a day): the next search reads the graphs. */
  refreshCache: (workspaceId: string) =>
    request<{ refreshed: boolean }>(`/cache/refresh?${ws(workspaceId)}`, { method: 'POST' }),
  save: (workspaceId: string, topic: SearchTopic) => {
    const { id, source: _source, ...body } = topic;
    return request<SearchTopic>(`/${encodeURIComponent(id)}?${ws(workspaceId)}`, { method: 'PUT', body: JSON.stringify(body) });
  },
  reset: (workspaceId: string, topicId: string) =>
    request<{ topic: SearchTopic | null }>(`/${encodeURIComponent(topicId)}?${ws(workspaceId)}`, { method: 'DELETE' }),
  preview: (workspaceId: string, role: QueryRole, query: string, params: Record<string, string | number>, graphs: string[] = []) =>
    request<PreviewResult>('/preview', {
      method: 'POST',
      body: JSON.stringify({ workspace_id: workspaceId, role, query, params, graphs }),
    }),
};
