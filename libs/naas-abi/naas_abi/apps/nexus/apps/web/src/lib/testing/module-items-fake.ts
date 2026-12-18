/**
 * A fake of what `useModuleItems` reads and writes (the offer, IAM's publishers and resources),
 * for the page tests of Agents, Apps and Workflows. A test mocks `createOfferApi` and
 * `createIamAdminApi` to return `moduleItemsFake.offer` and `.iam`, then `set`s the catalog.
 */
import type { OfferApi, OfferChange, OfferItem, OfferKind, OfferState } from '@/lib/access-model/workspace-offer';
import type { IamAdminApi } from '@/lib/iam-admin/api';
import type { ResourceQuery } from '@/lib/iam-admin/types';

const SCOPE = 'abi:nexus:organization/acme/nexus:workspace/ws-1';

export type FakeCatalog = {
  /** What the policy offers. */
  offered?: Partial<Record<OfferKind, OfferItem[]>>;
  /** Each module's items by type (`agent`, `app`, `workflow`, `pipeline`). */
  modules?: Record<string, Partial<Record<string, { name: string; label?: string }[]>>>;
  editable?: boolean;
  /** The API's `allow_list`: false for an access policy in an older form (#1910). */
  allowList?: boolean;
  /** The access policy read; null for a level that has none yet. */
  accessPolicy?: OfferState['access_policy'];
  /** The API's ceiling (`OfferState.ceiling`): what an organization's admins may list (#1982). */
  ceiling?: Partial<Record<OfferKind, OfferItem[]>> | null;
};

export function createModuleItemsFake() {
  let catalog: FakeCatalog = {};
  let offered: Record<OfferKind, OfferItem[]> = { agents: [], apps: [], workflows: [], pipelines: [], jobs: [] };
  const saves: { changes: OfferChange[]; policyId: string | null }[] = [];
  const reads: (string | null)[] = [];
  /** The target of each read and save (a workspace, `org:<id>`, `new-organizations`). */
  const readTargets: string[] = [];
  const saveTargets: string[] = [];

  const state = (): OfferState => ({
    workspace_id: 'ws-1',
    scope: SCOPE,
    access_policy:
      catalog.accessPolicy !== undefined ? catalog.accessPolicy : { id: 'pol_access', name: 'Alpha access', owner_scope: SCOPE },
    editable: catalog.editable ?? true,
    ...(catalog.allowList !== undefined ? { allow_list: catalog.allowList } : {}),
    whole_module: '*',
    offered: { ...offered },
    ...(catalog.ceiling !== undefined ? { ceiling: catalog.ceiling as OfferState['ceiling'] } : {}),
  });

  const offer = {
    read: async (workspaceId: string, policyId?: string | null) => {
      reads.push(policyId ?? null);
      readTargets.push(workspaceId);
      return state();
    },
    save: async (workspaceId: string, changes: OfferChange[], policyId?: string | null) => {
      saves.push({ changes, policyId: policyId ?? null });
      saveTargets.push(workspaceId);
      for (const change of changes) {
        const kept = offered[change.kind].filter((i) => !(i.module === change.module && i.name === change.name));
        offered = { ...offered, [change.kind]: change.offered ? [...kept, { module: change.module, name: change.name }] : kept };
      }
      return state();
    },
  } as unknown as OfferApi;

  const iam = {
    publishers: async (scope: string) => ({
      scope,
      publishers: Object.entries(catalog.modules ?? {}).map(([id, types]) => ({
        id,
        kind: 'module',
        types: Object.keys(types).map((type) => ({ service: 'module', type, module: id })),
      })),
    }),
    resources: async (query: ResourceQuery) => ({
      scope: query.scope,
      service: query.service,
      type: query.type,
      items: (catalog.modules?.[query.module ?? '']?.[query.type] ?? []).map((item) => ({
        name: `${query.scope}/module:${query.type}/${query.module}/${item.name}`,
        id: `${query.module}/${item.name}`,
        label: item.label ?? item.name,
        description: '',
      })),
      next_cursor: null,
      listed: true,
    }),
  } as unknown as IamAdminApi;

  return {
    offer,
    iam,
    saves,
    reads,
    readTargets,
    saveTargets,
    set(next: FakeCatalog) {
      catalog = next;
      offered = { agents: [], apps: [], workflows: [], pipelines: [], jobs: [], ...next.offered } as Record<OfferKind, OfferItem[]>;
      saves.length = 0;
      reads.length = 0;
      readTargets.length = 0;
      saveTargets.length = 0;
    },
  };
}

export const moduleItemsFake = createModuleItemsFake();
