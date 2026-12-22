'use client';

import { useEffect, useId, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { IamAdminError, type IamAdminApi } from '@/lib/iam-admin/api';
import type { AttachablePolicy, PrincipalKind } from '@/lib/iam-admin/types';
import { isPlatformAccess, isServiceAccountPolicy } from '../builtins';
import { principalKindOf, roleOfPolicy } from '../roles/role-change';
import './attachments.css';

export { isServiceAccountPolicy };

export type PrincipalChoice = { id: string; label: string; kind?: PrincipalKind; email?: string | null };

/** A user's built-in role is a membership (People & roles' role column, Members), never a bare
 *  attachment; a group or a service account takes one. What comes with a role (its platform
 *  companions) is IAM's to attach, offered to nobody. A service account's policy is offered
 *  only to a service account, never to a person or a group, and `builtin.self`, which every
 *  user holds already, to neither. A principal not among the known
 *  ones is told by its id. */
export function offeredTo(policy: AttachablePolicy, principal: PrincipalChoice | undefined): boolean {
  if (isPlatformAccess(policy.id)) return false;
  const kind = principal?.kind ?? (principal ? principalKindOf(principal.id) : 'user');
  if (isServiceAccountPolicy(policy.id) && kind !== 'service_account') return false;
  // Every user holds it already, with no attachment (core `roles.SELF`): to a person or a
  // group, attaching it would change nothing.
  if (policy.id === 'builtin.self' && kind !== 'service_account') return false;
  return !(roleOfPolicy(policy.id) && kind === 'user');
}

/**
 * Attach a policy to a principal at a scope (null: platform-wide). The policies offered are
 * those IAM lets the caller attach there (`attachable`). The principal is picked from
 * ``principals`` or typed as an IAM id; with ``principalId`` it is fixed (a group's page, a
 * person's), of ``principalKind`` (a group by default).
 */
export function AttachForm({
  api,
  scope,
  principals,
  principalId: fixed,
  principalKind: fixedKind = 'group',
  onAttached,
}: {
  api: IamAdminApi;
  scope: string | null;
  principals: PrincipalChoice[];
  principalId?: string;
  principalKind?: PrincipalKind;
  onAttached: () => void;
}) {
  const t = useTranslations('access.attachments.form');
  const tc = useTranslations('common');
  const [policies, setPolicies] = useState<AttachablePolicy[] | null>(null);
  const [policyId, setPolicyId] = useState('');
  const [principalId, setPrincipalId] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const listId = useId();
  const target = (fixed ?? principalId).trim();
  const principal = useMemo<PrincipalChoice | undefined>(
    () =>
      principals.find((p) => p.id === target) ??
      (target ? { id: target, label: target, kind: fixed ? fixedKind : principalKindOf(target) } : undefined),
    [principals, target, fixed, fixedKind],
  );

  useEffect(() => {
    let cancelled = false;
    setPolicies(null);
    api
      .attachable(scope ?? '')
      .then((found) => {
        if (cancelled) return;
        setPolicies(found.items);
        setError(null);
      })
      .catch((e: unknown) => !cancelled && (setPolicies([]), setError(e instanceof Error ? e.message : String(e))));
    return () => {
      cancelled = true;
    };
  }, [api, scope]);

  const offered = useMemo(() => (policies ?? []).filter((p) => offeredTo(p, principal)), [policies, principal]);
  // Nothing is chosen until the caller picks a policy: one click never attaches the first.
  const chosen = offered.some((p) => p.id === policyId) ? policyId : '';

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.attach({ policy_id: chosen, principal_id: target, scope });
      if (!fixed) setPrincipalId('');
      onAttached();
    } catch (e) {
      setError(e instanceof IamAdminError || e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      className="access-att-form"
      aria-label={t('aria')}
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <label className="access-att-field">
        <span>{tc('policy')}</span>
        <select
          className="access-att-input"
          aria-label={t('policyAria')}
          value={chosen}
          disabled={!offered.length}
          onChange={(event) => setPolicyId(event.target.value)}
        >
          {offered.length > 0 && <option value="">{t('choose')}</option>}
          {offered.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name} ({p.id})
            </option>
          ))}
          {policies !== null && offered.length === 0 && <option value="">{t('none')}</option>}
        </select>
      </label>
      {!fixed && (
        <label className="access-att-field">
          <span>{t('to')}</span>
          <input
            type="text"
            className="access-att-input"
            aria-label={t('principalAria')}
            list={listId}
            autoComplete="off"
            placeholder={t('principalPlaceholder')}
            value={principalId}
            onChange={(event) => setPrincipalId(event.target.value)}
          />
          <datalist id={listId}>
            {principals.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </datalist>
        </label>
      )}
      <button type="submit" className="access-att-button access-att-button-primary" disabled={busy || !chosen || !target}>
        {t('submit')}
      </button>
      {error && (
        <p className="access-att-error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}
