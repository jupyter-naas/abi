'use client';

import './access-base.css';
import './access.css';

import { useCallback, useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { useTranslations } from 'next-intl';
import { AccessBadgeContext, AccessHeaderSlotContext, AccessInstanceContext } from './access-list';
import { createIamAdminApi, type IamAdminApi } from '@/lib/iam-admin/api';
import type { InviteProviders } from '@/lib/invitations';
import { useIamAccess } from '@/lib/iam-admin/use-access';
import { createAccessDirectory, type AccessDirectory } from './access-directory';
import type { AccessNavigation } from './access-props';
import type { AccessScope } from './access-scope';
import { useScopeLabel } from './access-scope';
import { accessSectionKey, opensSection, type AccessSection } from './access-sections';

function ViewLoading() {
  const tc = useTranslations('common');
  return (
    <p className="access-empty" role="status" data-access-loading="">
      {tc('loading')}
    </p>
  );
}

// Each page of Access loads its own view on first open (#1609): a page never brings the
// code of the five others (the policy builder above all).
const PoliciesView = dynamic(() => import('./policies/policies').then((m) => m.PoliciesView), {
  loading: ViewLoading,
});
const GroupsView = dynamic(() => import('./groups/groups').then((m) => m.GroupsView), { loading: ViewLoading });
const ServiceAccountsView = dynamic(
  () => import('./service-accounts/service-accounts').then((m) => m.ServiceAccountsView),
  { loading: ViewLoading },
);
const ApprovalsView = dynamic(() => import('./approvals/approvals').then((m) => m.ApprovalsView), {
  loading: ViewLoading,
});
const SimulatorView = dynamic(() => import('./simulator/simulator').then((m) => m.SimulatorView), {
  loading: ViewLoading,
});

/** Where a level's pages are: an Access page (with what it has open), and a person's page,
 *  null where the caller may open none. */
export type AccessHrefs = {
  page: (section: AccessSection, id?: string | null) => string;
  person: ((personId: string) => string) | null;
};

export type AccessPageProps = {
  section: AccessSection;
  /** The scopes this page manages, the first shown first: the platform; an organization and
   *  its workspaces; one workspace. */
  scopes: AccessScope[];
  /** The one picked (an index into ``scopes``), and told when another is. */
  picked?: number;
  onPick?: (index: number) => void;
  /** What the address has open: a policy's id (or `new`), a group's id. */
  focus?: string | null;
  hrefs: AccessHrefs;
  /** Opens a page of the app (the router's push; tests pass a fake). */
  navigate: (href: string) => void;
  /** Bumped by the page's refresh button. */
  nonce?: number;
  /** Tests pass fakes; the pages use the real API and member routes. */
  api?: IamAdminApi;
  directory?: AccessDirectory;
  loadProviders?: () => Promise<InviteProviders>;
  /** Where the page puts its own action (Create …): a slot in its level's page header. */
  headerSlot?: HTMLElement | null;
  /** Told the count badge of the list shown (null: none), for the page title. */
  onBadge?: (badge: string | null) => void;
  /** Told whether an instance's page is shown (a row clicked opens it before the address
   *  follows): its level hides the list's header for it. */
  onInstance?: (open: boolean) => void;
};

/**
 * One page of Access (Policies, Groups, Service accounts, Module approvals, Simulator, Audit),
 * the scope as a parameter: the same components at every level. IAM says what the caller may
 * do at the scope (`GET /api/iam/admin/access?scope=`), and that alone decides whether the page
 * shows and its buttons. A policy's or a group's page has its own address (``hrefs.page`` with
 * its id); a name links to a person's page where the level has one the caller opens
 * (``hrefs.person``) and to a group's where its Groups page is shown.
 */
export function AccessPage({
  section,
  scopes,
  picked = 0,
  onPick,
  focus = null,
  hrefs,
  navigate,
  nonce = 0,
  api,
  directory,
  loadProviders,
  headerSlot = null,
  onBadge,
  onInstance,
}: AccessPageProps) {
  const t = useTranslations('access.page');
  const tCommon = useTranslations('common');
  const scopeLabel = useScopeLabel();
  // An instance's page is shown alone: what the view says, else (before it says) the address.
  const [instance, setInstance] = useState<boolean | null>(null);
  const reportInstance = useCallback(
    (open: boolean) => {
      setInstance(open);
      onInstance?.(open);
    },
    [onInstance],
  );
  const alone = instance ?? !!focus;
  const client = useMemo(() => api ?? createIamAdminApi(), [api]);
  const people = useMemo(() => directory ?? createAccessDirectory(), [directory]);
  const chosen = scopes[Math.min(picked, scopes.length - 1)];
  const chosenKey = JSON.stringify(chosen ?? null);
  // The page reloads on a change of scope, not on a new array of the same scopes.
  // A scope with no label of its own is named by its level, in the page's language.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const scope = useMemo(() => chosen && { ...chosen, label: scopeLabel(chosen) }, [chosenKey, scopeLabel]);
  // Refresh asks IAM again too: a grant or a revoke made elsewhere changes the page.
  const { access, loading, error, can } = useIamAccess(scope?.value ?? undefined, client, { reload: nonce });

  const showsGroups = opensSection(access, 'groups');
  const open: AccessNavigation = useMemo(
    () => ({
      person: hrefs.person ? (id) => navigate(hrefs.person!(id)) : undefined,
      group: showsGroups ? (id) => navigate(hrefs.page('groups', id)) : undefined,
    }),
    [hrefs, navigate, showsGroups],
  );

  if (!scope) return null;

  // The scope picker is the list's: an instance's page is shown alone.
  const picker = scopes.length > 1 && !alone && (
    <label className="access-scope-picker">
      <span>{t('manage')}</span>
      <select
        className="access-input"
        aria-label={tCommon('scope')}
        value={Math.min(picked, scopes.length - 1)}
        onChange={(e) => onPick?.(Number(e.target.value))}
      >
        {scopes.map((s, i) => (
          <option key={s.value ?? 'platform'} value={i}>
            {scopeLabel(s)}
          </option>
        ))}
      </select>
    </label>
  );

  let body: React.ReactNode;
  // The list starts with the permission read. A refusal replaces it once that read answers.
  if (error) {
    body = (
      <p className="access-source-note" role="status">
        <strong>{t('unavailable')}</strong> {error}
      </p>
    );
  } else if (!loading && !opensSection(access, section)) {
    body = (
      <p className="access-empty" role="status" data-access-refused="">
        {t('refused', { section: accessSectionKey(section) })}
      </p>
    );
  } else {
    const props = { api: client, can, scope, directory: people, nonce, open };
    const views: Record<AccessSection, () => React.ReactNode> = {
      policies: () => (
        <PoliciesView {...props} focus={focus} onFocus={(id) => navigate(hrefs.page('policies', id))} />
      ),
      groups: () => (
        <GroupsView
          {...props}
          loadProviders={loadProviders}
          focus={focus}
          onFocus={(id) => navigate(hrefs.page('groups', id))}
        />
      ),
      'service-accounts': () => <ServiceAccountsView {...props} />,
      approvals: () => <ApprovalsView {...props} />,
      simulator: () => <SimulatorView {...props} />,
    };
    body = (
      <div className="access-body" key={`${scope.value ?? 'platform'}/${section}`}>
        {views[section]()}
      </div>
    );
  }

  return (
    <AccessInstanceContext.Provider value={reportInstance}>
    <AccessBadgeContext.Provider value={onBadge ?? null}>
    <AccessHeaderSlotContext.Provider value={headerSlot}>
      <div className="access-tab" data-scope={scope.value ?? 'platform'} data-section={section}>
        {picker && <div className="access-header">{picker}</div>}
        {body}
      </div>
    </AccessHeaderSlotContext.Provider>
    </AccessBadgeContext.Provider>
    </AccessInstanceContext.Provider>
  );
}
