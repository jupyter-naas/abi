/**
 * Who owns a policy listed on a Policies page, as the page shows it: the owner's name (its
 * containers named as the caller may list them, `GET /resources`), what the caller may do with
 * the owner's policies (`GET /access?scope=<owner>`), and the policy's page at its owner. A
 * policy is edited at its owner, wherever it is listed.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { msg, useText, type Text } from '@/i18n/message';
import type { IamAdminApi } from '@/lib/iam-admin/api';
import { readIamAccess } from '@/lib/iam-admin/use-access';
import { usePermissionRevision, usePermissionSessionKey } from '@/lib/permission-cache';
import { accessPathAt } from '../access-paths';
import { PLATFORM, parseScope, type ContainerStep } from '../access-scope';
import { viewFlagActive } from '@/lib/view-flag';

export type PolicyOwner = {
  /** The owner's container, `abi:` for the platform. */
  scope: string;
  /** "Workspace Alpha (Acme)", "Organization Acme", "Platform": the ids while names are not
   *  known, or when the caller may not list them. */
  label: string;
  /** "Owned by workspace Alpha (Acme)", "Owned by the platform". */
  ownedBy: string;
  /** Whether the policy's page at its owner is linked (``ownerHref``): another level's,
   *  where the caller may manage something. */
  opens: boolean;
  /** At the owner: IAM's answer, false until known. */
  canUpdate: boolean;
  canDelete: boolean;
};

/** A container named by the steps up to and including ``index``. */
function containerAt(steps: ContainerStep[], index: number, scope: string): string {
  // The scope's own tokens, so each container is written exactly as IAM wrote the owner.
  const tokens = scope.slice(PLATFORM.length).split('/');
  return PLATFORM + tokens.slice(0, (index + 1) * 2).join('/');
}

/** The owner's parts, as the messages `access.scope.owner` and `.ownedBy` name them: its
 *  container's kind and name (from ``names`` or its id), then what it sits in. Null for what is
 *  not a container (shown as written). */
function ownerParts(owner: string, names: Record<string, string>) {
  const parsed = parseScope(owner);
  if (!parsed || parsed.below) return null;
  const steps = parsed.containers;
  if (steps.length === 0) return { kind: 'platform', type: '', name: '', above: '' };
  const named = steps.map((step, i) => names[containerAt(steps, i, owner)]);
  const last = steps.length - 1;
  const step = steps[last];
  const kind = step.service === 'nexus' && (step.type === 'organization' || step.type === 'workspace') ? step.type : 'other';
  const above = steps
    .slice(0, last)
    .map((s, i) => named[i] || s.id)
    .reverse()
    .join(', ');
  return { kind, type: step.type.replace(/_/g, ' '), name: named[last] || step.id, above };
}

/** A scope's words as `access.scope.owner` says them (`Workspace Alpha (Acme)`, ", and all
 *  below it" with ``below``); what is not a container, as written. */
export function ownerText(scope: string | null | undefined, names: Record<string, string> = {}, below = false): Text {
  const owner = scope ?? PLATFORM;
  const parts = ownerParts(owner, names);
  if (!parts) return owner;
  const type = parts.type ? `${parts.type[0].toUpperCase()}${parts.type.slice(1)}` : '';
  return msg('access.scope.owner', {
    ...parts,
    type,
    hasAbove: parts.above ? 'yes' : 'no',
    below: below ? 'yes' : 'no',
  });
}

/** "Owned by workspace Alpha (Acme)", "Owned by the platform" (`access.scope.ownedBy`). */
export function ownedByText(scope: string | null | undefined, names: Record<string, string> = {}): Text {
  const owner = scope ?? PLATFORM;
  const parts = ownerParts(owner, names);
  if (!parts) return msg('access.scope.ownedBy', { kind: 'raw', type: '', name: owner, above: '', hasAbove: 'no' });
  return msg('access.scope.ownedBy', { ...parts, hasAbove: parts.above ? 'yes' : 'no' });
}

/** The owner in words in the page's language: its container, then what it sits in, in
 *  parentheses (`Workspace Alpha (Acme)`), each named from ``names`` (container → name) or by
 *  its id. */
export function useOwnerLabel(): (scope: string | null | undefined, names?: Record<string, string>) => string {
  const text = useText();
  return useCallback((scope: string | null | undefined, names: Record<string, string> = {}) => text(ownerText(scope, names)), [text]);
}

/** The owner's Policies, on the page of ``policyId``: the platform's, an organization's or a
 *  workspace's; none for a container another module declares. */
export function ownerHref(scope: string | null | undefined, policyId?: string): string | null {
  return accessPathAt(scope, 'policies', policyId);
}

/** The containers to name for ``scopes``: each step of each, once (a scope below a container,
 *  `<container>/*`, names that container's steps). */
function containersOf(scopes: string[]): { container: string; step: ContainerStep }[] {
  const found = new Map<string, ContainerStep>();
  for (const scope of scopes) {
    const parsed = parseScope(scope);
    if (!parsed) continue;
    parsed.containers.forEach((step, i) => found.set(containerAt(parsed.containers, i, scope), step));
  }
  return [...found].map(([container, step]) => ({ container, step }));
}

/** A container's name, as the caller lists it at the container itself: empty when they may not
 *  list it (its id is shown), null when the listing failed (asked again later). */
async function nameOf(api: IamAdminApi, container: string, step: ContainerStep): Promise<string | null> {
  try {
    const page = await api.resources({ scope: container, service: step.service, type: step.type, q: step.id, limit: 5 });
    return page.items.find((item) => item.name === container)?.label || '';
  } catch {
    return null;
  }
}

/** The key of a scope for ``useActionsAt``: the platform (`abi:`) and an attachment made
 *  everywhere (null) are both answered on the platform. */
export function actionsKey(scope: string | null | undefined): string {
  return scope ?? PLATFORM;
}

/** IAM's answer at a scope, or null when it could not be read (asked again later). */
async function actionsAt(api: IamAdminApi, scope: string, refresh = false): Promise<Record<string, boolean> | null> {
  try {
    const view = await readIamAccess(api, scope === PLATFORM ? undefined : scope, refresh);
    return view?.actions ?? {};
  } catch {
    return null;
  }
}

const sorted = (scopes: (string | null | undefined)[]) => [...new Set(scopes.map(actionsKey))].sort();

/**
 * Ask ``fetch`` once for each of ``keys`` while the component lives, again for all of them when
 * ``reload`` changes (the page's Refresh), and again for one whose answer was null (a failure)
 * the next time the keys or ``reload`` change. An answer arriving after the keys changed is kept:
 * it is still the answer for its key.
 */
function useAnswers<T>(
  keys: string[],
  fetch: (key: string, refresh: boolean) => Promise<T | null>,
  reload: number,
  api: IamAdminApi,
): Record<string, T> {
  const session = usePermissionSessionKey();
  const revision = usePermissionRevision();
  const [answer, setAnswer] = useState<{ session: string; api: IamAdminApi; found: Record<string, T> }>({ session, api, found: {} });
  const asked = useRef(new Set<string>());
  const round = useRef({ reload, session, revision, api });
  const mounted = useRef(true);
  useEffect(
    () => () => {
      mounted.current = false;
    },
    [],
  );
  useEffect(() => {
    mounted.current = true;
    const refresh = round.current.reload !== reload;
    if (refresh || round.current.session !== session || round.current.revision !== revision || round.current.api !== api) {
      round.current = { reload, session, revision, api };
      asked.current.clear();
    }
    for (const key of keys) {
      if (asked.current.has(key)) continue;
      asked.current.add(key);
      // An answer from before a reload never overwrites a newer one.
      const asking = round.current;
      void fetch(key, refresh).then((value) => {
        if (!mounted.current || round.current !== asking) return;
        if (value === null) {
          asked.current.delete(key);
          return;
        }
        setAnswer((current) => ({ session, api, found: { ...(current.session === session && current.api === api ? current.found : {}), [key]: value } }));
      });
    }
    // Asked again only for a key not asked yet, or on a reload.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keys.join('\n'), reload, session, revision, api]);
  return answer.session === session && answer.api === api ? answer.found : {};
}

/**
 * The names of the containers ``scopes`` are made of (container → name), as the caller may
 * list them (`GET /resources` at each): for ``ownerText`` and ``levelText``. Each container
 * is asked once; one the caller may not list stays unnamed (its id is shown).
 */
export function useContainerNames(
  api: IamAdminApi,
  scopes: (string | null | undefined)[],
  reload = 0,
): Record<string, string> {
  const containers = useMemo(() => new Map(containersOf(sorted(scopes)).map((c) => [c.container, c.step])), [scopes]);
  // A view is one workspace: the containers above it are outside it, and their names are not read.
  const keys = useMemo(() => (viewFlagActive() ? [] : [...containers.keys()]), [containers]);
  const found = useAnswers(keys, (container) => nameOf(api, container, containers.get(container)!), reload, api);
  // A container the caller may not list keeps its id: no name for it.
  return useMemo(() => Object.fromEntries(Object.entries(found).filter(([, name]) => name)), [found]);
}

/**
 * What the caller may do at each of ``scopes`` (`GET /access?scope=`, by ``actionsKey``), but
 * at ``here``, the page's own scope, whose answer is the page's ``can``. Unknown (not asked yet,
 * or not read) is an empty record: no button shows before IAM says it will answer. ``reload``
 * (the page's Refresh) asks every level again.
 */
export function useActionsAt(
  api: IamAdminApi,
  scopes: (string | null | undefined)[],
  here: string,
  can: (action: string) => boolean,
  reload = 0,
): (scope: string | null | undefined) => Record<string, boolean> {
  // In a view only what lies below the viewed workspace is asked about: the platform's and the
  // organization's levels are outside it.
  const keys = useMemo(
    () =>
      sorted(scopes).filter(
        (scope) => scope !== here && (!viewFlagActive() || (!!scope && scope.startsWith(`${here}/`))),
      ),
    [scopes, here],
  );
  const found = useAnswers(keys, (scope, refresh) => actionsAt(api, scope, refresh), reload, api);
  return useCallback(
    (scope: string | null | undefined) => {
      const at = actionsKey(scope);
      if (at === here) {
        return new Proxy({}, { get: (_target, action: string) => can(action) }) as Record<string, boolean>;
      }
      return found[at] ?? {};
    },
    [found, here, can],
  );
}

/**
 * The owners of the policies a page lists, by owner scope. ``here`` is the page's own scope:
 * its rights are the page's (``can``), so IAM is asked only about the others, once each.
 */
export function usePolicyOwners(
  api: IamAdminApi,
  scopes: (string | null | undefined)[],
  here: string,
  can: (action: string) => boolean,
  reload = 0,
): Record<string, PolicyOwner> {
  const owners = useMemo(() => sorted(scopes), [scopes]);
  const names = useContainerNames(api, owners, reload);
  const at = useActionsAt(api, owners, here, can, reload);
  const text = useText();

  return useMemo(() => {
    const found: Record<string, PolicyOwner> = {};
    for (const owner of owners) {
      const actions = at(owner);
      const any = owner === here || Object.values(actions).some(Boolean);
      found[owner] = {
        scope: owner,
        label: text(ownerText(owner, names)),
        ownedBy: text(ownedByText(owner, names)),
        opens: owner !== here && any && ownerHref(owner) !== null,
        canUpdate: !!actions['iam:UpdatePolicy'],
        canDelete: !!actions['iam:DeletePolicy'],
      };
    }
    return found;
  }, [owners, here, at, names, text]);
}
