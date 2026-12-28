'use client';

/**
 * The Orchestrations jobs behind the Datasets pages, read once per page (not per card): the
 * workspace's (`/api/workspaces/{id}/orchestrations`, what IAM lets the person see there) or
 * the platform's (`/api/admin/system/jobs`). `lineageFor(namespace)` gives the module that
 * publishes it and its jobs (`dataset-lineage-model`). Jobs that can't be read (the feature
 * off, no right) are none: every namespace then has no module, and no freshness.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { authFetch } from '@/stores/auth';
import { msg, type Text } from '@/i18n/message';
import type { Fetch } from '@/app/settings/system/data/data-api';
import { JOBS_API, createJobsApi, workspaceJobsApi, type JobsApi } from '@/app/settings/system/orchestrations/jobs-api';
import type { JobView } from '@/app/settings/system/orchestrations/jobs-types';
import { namespaceLineage, orchestrationsJobHref, type NamespaceLineage } from './dataset-lineage-model';
import type { DatasetsScope } from './datasets-types';

/** The jobs API of a Datasets page: its workspace's, or the platform's. */
export function datasetsJobsApi(scope: DatasetsScope, workspaceId?: string | null, fetcher: Fetch = authFetch): JobsApi {
  return scope === 'workspace' && workspaceId
    ? createJobsApi(fetcher, workspaceJobsApi(workspaceId))
    : createJobsApi(fetcher, JOBS_API);
}

export interface NamespaceJobsOptions {
  scope: DatasetsScope;
  /** The workspace (scope 'workspace'): its jobs and its Orchestrations links. */
  workspaceId?: string | null;
  /** The jobs API; by default `datasetsJobsApi(scope, workspaceId)`. Null reads nothing. */
  api?: JobsApi | null;
  /** The time the intervals are computed at (tests); now by default. */
  now?: number;
}

export interface NamespaceJobs {
  /** Every job read, null while loading (or when they can't be read). */
  jobs: JobView[] | null;
  loading: boolean;
  /** Why the jobs can't be read; the pages show no freshness then. */
  error: Text | null;
  /** The module that publishes `namespace`, its jobs and their schedule intervals. */
  lineageFor: (namespace: string) => NamespaceLineage;
}

export function useNamespaceJobs({ scope, workspaceId = null, api: injected, now: fixedNow }: NamespaceJobsOptions): NamespaceJobs {
  const api = useMemo(
    () => (injected !== undefined ? injected : scope === 'workspace' && !workspaceId ? null : datasetsJobsApi(scope, workspaceId)),
    [injected, scope, workspaceId],
  );
  const [jobs, setJobs] = useState<JobView[] | null>(null);
  const [loading, setLoading] = useState(Boolean(api));
  const [error, setError] = useState<Text | null>(null);
  const [readAt, setReadAt] = useState(() => fixedNow ?? Date.now());

  useEffect(() => {
    if (!api) {
      setJobs(null);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    api
      .overview(controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        if (result.ok) {
          setJobs(result.data.jobs);
          setError(null);
        } else {
          setJobs(null);
          setError(result.reason);
        }
        setReadAt(fixedNow ?? Date.now());
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : msg('datasets.lineage.loadFailed'));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [api, fixedNow]);

  const link = useCallback((key: string) => orchestrationsJobHref(scope, workspaceId, key), [scope, workspaceId]);
  // One lineage per namespace while the jobs stay the same.
  const lineageFor = useMemo(() => {
    const cache = new Map<string, NamespaceLineage>();
    return (namespace: string) => {
      let found = cache.get(namespace);
      if (!found) {
        found = namespaceLineage(namespace, jobs ?? [], link, readAt);
        cache.set(namespace, found);
      }
      return found;
    };
  }, [jobs, link, readAt]);

  return { jobs, loading, error, lineageFor };
}
