'use client';

/**
 * The policy a workspace's Features and Access pages set: "<W> access" (the workspace's offer)
 * first, then the workspace's other policies, picked atop each of those pages
 * (`WorkspacePolicyPicker`, the Policy dropdown of the organization's and the platform's pages;
 * Access › Features, Core Services and Modules draw their own, `onPolicyChange`). The pick is the
 * URL's `?policy=` (`settings-policy.ts`): one choice for every one of those pages, carried by the
 * links of the Settings column, which remembers it while another page is open (Users, General).
 * With another policy than "<W> access", the column's Features group lists the pages of the
 * features it grants.
 */
import { useCallback, useEffect, type ReactNode } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { create } from 'zustand';
import { PolicyPicker } from '@/components/settings/policy-picker';
import {
  createFeatureAccessApi,
  type FeatureAccessApi,
} from '@/app/workspace/[workspaceId]/settings/features/feature-access-api';
import { editsOffer, type FeatureAccessState } from '@/app/workspace/[workspaceId]/settings/features/feature-access-model';
import { grantedLinks, policyDriven, policyOfSearch, withPolicy, withPolicySearch } from './settings-policy';
import type { SettingsLink, SettingsLinkGroup } from './settings-levels';

type PolicyView = { status: 'loading' } | { status: 'ready'; state: FeatureAccessState } | { status: 'failed' };

const viewKey = (workspaceId: string, policyId: string | null) => `${workspaceId}|${policyId ?? ''}`;

/**
 * What the column and the pages' pickers know of a workspace's policies, by workspace and policy
 * picked: the list a picker offers and the features the policy grants (one read of
 * `/feature-access?policy=`).
 * `forget` drops a workspace's, read again when the column next shows it (a page changed what a
 * policy grants).
 */
export const usePolicyViewStore = create<{
  views: Record<string, PolicyView>;
  load: (workspaceId: string, policyId: string | null, api?: FeatureAccessApi) => void;
  forget: (workspaceId: string) => void;
}>((set, get) => ({
  views: {},
  load: (workspaceId, policyId, api = createFeatureAccessApi()) => {
    const key = viewKey(workspaceId, policyId);
    // A failed read is read again next time, not kept.
    const known = get().views[key];
    if (known && known.status !== 'failed') return;
    set((s) => ({ views: { ...s.views, [key]: { status: 'loading' } } }));
    api.read(workspaceId, policyId).then(
      (state) => set((s) => ({ views: { ...s.views, [key]: { status: 'ready', state } } })),
      () => set((s) => ({ views: { ...s.views, [key]: { status: 'failed' } } }))
    );
  },
  forget: (workspaceId) =>
    set((s) => ({
      views: Object.fromEntries(Object.entries(s.views).filter(([key]) => !key.startsWith(`${workspaceId}|`))),
    })),
}));

/**
 * The policy picked last in each workspace (null: "<W> access"), as a page that sets it last had
 * it in its URL: the column's links carry it from any other page of the workspace's Settings, so
 * the next of those pages opens on it.
 */
export const usePolicyChoiceStore = create<{
  chosen: Record<string, string | null>;
  remember: (workspaceId: string, policyId: string | null) => void;
}>((set) => ({
  chosen: {},
  remember: (workspaceId, policyId) =>
    set((s) => (s.chosen[workspaceId] === policyId ? s : { chosen: { ...s.chosen, [workspaceId]: policyId } })),
}));

/**
 * The policy a page of a workspace's Features or Access sets (`?policy=`, null: "<W> access"),
 * remembered as the workspace's choice, and `pick`, which opens the same page on another one.
 * Reads the URL's search: render it inside a Suspense boundary.
 */
export function usePagePolicy(workspaceId: string): {
  policyId: string | null;
  pick: (policyId: string | null) => void;
} {
  const router = useRouter();
  const pathname = usePathname() ?? '';
  const search = useSearchParams();
  const policyId = policyOfSearch(search);
  const remember = usePolicyChoiceStore((s) => s.remember);
  useEffect(() => {
    remember(workspaceId, policyId);
  }, [remember, workspaceId, policyId]);
  const pick = useCallback(
    (next: string | null) => router.push(withPolicySearch(pathname, search, next)),
    [router, pathname, search]
  );
  return { policyId, pick };
}

/** The class of the row under a page's header that holds its pickers (the platform's pages). */
export const PICKER_ROW_CLASS = '-mt-3 flex flex-wrap items-center justify-start gap-4';

/**
 * The Policy dropdown atop a page of a workspace's Features: the workspace's policies as
 * `/feature-access` lists them, "<W> access" first and picked by default; another one opens the
 * page on it (`?policy=`). Given to a page's `pickerPrefix`, or drawn in its own row (`row`)
 * under the header of a page that has none.
 */
export function WorkspacePolicyPicker({ workspaceId, row = false }: { workspaceId: string; row?: boolean }) {
  const { policyId, pick } = usePagePolicy(workspaceId);
  const load = usePolicyViewStore((s) => s.load);
  const view = usePolicyViewStore((s) => s.views[viewKey(workspaceId, policyId)]);
  useEffect(() => {
    load(workspaceId, policyId);
  }, [load, workspaceId, policyId]);
  const state = view?.status === 'ready' ? view.state : null;
  if (!state) return null;
  const access = state.access_policy;
  const picker = (
    <PolicyPicker
      policies={state.policies}
      current={state.policy ?? access}
      value={policyId ?? access?.id}
      onChange={(id) => {
        const next = access && id === access.id ? null : id;
        if (next !== policyId) pick(next);
      }}
    />
  );
  return row ? (
    <div className={PICKER_ROW_CLASS} data-policy-picker="">
      {picker}
    </div>
  ) : (
    picker
  );
}

/** What the column does with the policy picked: the links it carries and the Features group's
 *  pages. */
export type PolicyNav = {
  /** A link's href, with the policy picked when it opens one of the pages that set it. */
  href: (href: string) => string;
  /** A group's links: the Features group's under another policy, those of what it grants. */
  links: (group: SettingsLinkGroup) => SettingsLink[];
};

/**
 * A workspace's Settings column under the policy picked: the URL's (`?policy=`) on a page that
 * sets it, else the one the workspace's pages had last. `children` draws the groups with it.
 * Reads the URL's search: render it inside a Suspense boundary.
 */
export function WorkspacePolicyNav({
  workspaceId,
  children,
}: {
  workspaceId: string;
  children: (nav: PolicyNav) => ReactNode;
}) {
  const pathname = usePathname() ?? '';
  const onPolicyPage = policyDriven(pathname);
  const urlPolicy = policyOfSearch(useSearchParams());
  const remembered = usePolicyChoiceStore((s) => s.chosen[workspaceId] ?? null);
  const remember = usePolicyChoiceStore((s) => s.remember);
  // The URL is the choice wherever it says one: a page that sets the policy, opened without
  // `?policy=`, is on "<W> access".
  const policyId = onPolicyPage ? urlPolicy : remembered;
  useEffect(() => {
    if (onPolicyPage) remember(workspaceId, urlPolicy);
  }, [onPolicyPage, remember, workspaceId, urlPolicy]);
  const load = usePolicyViewStore((s) => s.load);
  const view = usePolicyViewStore((s) => s.views[viewKey(workspaceId, policyId)]);
  useEffect(() => {
    load(workspaceId, policyId);
  }, [load, workspaceId, policyId]);

  const state = view?.status === 'ready' ? view.state : null;
  // Another policy than "<W> access": the features it grants (Granted: `everyone`).
  const granted =
    policyId && state && !editsOffer(state)
      ? new Set(state.features.filter((row) => row.choice === 'everyone').map((row) => row.key))
      : null;
  const nav: PolicyNav = {
    href: (href) => (policyDriven(href) ? withPolicy(href, policyId) : href),
    links: (group) => (group.label === 'Features' ? grantedLinks(group.links, granted) : group.links),
  };
  return <>{children(nav)}</>;
}
