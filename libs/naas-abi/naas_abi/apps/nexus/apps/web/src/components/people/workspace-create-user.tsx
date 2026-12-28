'use client';

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { failureText } from '@/lib/invitations';
import { AlertCircle, ArrowLeft, UserPlus } from 'lucide-react';
import { AccountPageHeader } from '@/app/account/components/account-page-header';
import { AccountSectionCard } from '@/app/account/components/account-section-card';
import { Notice } from '@/components/ui/notice';
import { Checkbox } from '@/components/ui/checkbox';
// The creation pages' buttons: Cancel (secondary) then Create (primary, faded until it may create).
import '@/app/organizations/[orgId]/settings/users/users.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import { createPeopleApi, looksLikeEmail, type CreatedPerson, type PeopleApi } from '@/lib/people';
import {
  createMemberRolesApi,
  defaultRole,
  roleProblem,
  type MemberRolesApi,
  type RoleOptions,
  type RoleSelection,
} from '@/lib/member-roles';
import { RoleEditor } from './role-editor';
import '@/app/account/profile/profile.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/organizations/[orgId]/settings/users/users.css';

const NO_OPTIONS: RoleOptions = { groups: [], policies: [] };

/** What the create request carries of the Role: the level and the admins group. */
export function createdAccess(
  options: RoleOptions,
  role: RoleSelection,
): { level: 'member' | 'viewer' | 'external_viewer' | null; admin: boolean } {
  const chosen = options.groups.filter((g) => role.groups.includes(g.id));
  const level = chosen.find((g) => g.kind === 'level')?.level ?? null;
  return { level, admin: chosen.some((g) => g.kind === 'admins') };
}

/**
 * Create user (Workspace settings › Users › Create user): their email, their full name, and
 * their Role here: Members and the workspace's own group to start with, groups and policies
 * added or removed. The person is created at once (invited until they first sign in), or
 * linked when the email already has an account; then their Role is made what was picked.
 */
export function WorkspaceCreateUserForm({
  workspaceId,
  workspaceName,
  prefill,
  back,
  onCreated,
  onCancel,
  api,
  rolesApi,
}: {
  workspaceId: string;
  workspaceName: string;
  prefill?: { email?: string; name?: string };
  /** Where "← Users" goes. */
  back: { href: string; label: string };
  /** `warning`: created, but something to say (their Role not all made). */
  onCreated: (created: CreatedPerson, warning: string | null) => void;
  onCancel: () => void;
  api?: Pick<PeopleApi, 'createInWorkspace'>;
  rolesApi?: Pick<MemberRolesApi, 'options' | 'set'>;
}) {
  const t = useTranslations('people.createUser');
  const tc = useTranslations('common');
  const text = useText();
  const people = useMemo(() => api ?? createPeopleApi(), [api]);
  const roles = useMemo(() => rolesApi ?? createMemberRolesApi(), [rolesApi]);
  const scope = useMemo(() => ({ kind: 'workspace' as const, id: workspaceId }), [workspaceId]);
  const [email, setEmail] = useState(prefill?.email ?? '');
  const [name, setName] = useState(prefill?.name ?? '');
  const [options, setOptions] = useState<RoleOptions>(NO_OPTIONS);
  const [role, setRole] = useState<RoleSelection>({ groups: [], policies: [] });
  const [loadError, setLoadError] = useState<Text>('');
  const [error, setError] = useState<Text>('');
  const [creating, setCreating] = useState(false);
  const [notify, setNotify] = useState(true);

  useEffect(() => {
    let live = true;
    roles
      .options(scope)
      .then((found) => {
        if (!live) return;
        setOptions(found);
        setRole(defaultRole(found));
      })
      .catch((e: unknown) => live && setLoadError(failureText(e, msg('people.createUser.errors.loadRoles'))));
    return () => {
      live = false;
    };
  }, [roles, scope]);

  const submit = async () => {
    setError('');
    if (!looksLikeEmail(email.trim())) {
      setError(msg('people.createUser.errors.invalidEmail'));
      return;
    }
    const problem = roleProblem(options, role);
    if (problem) {
      setError(problem);
      return;
    }
    setCreating(true);
    try {
      const access = createdAccess(options, role);
      const created = await people.createInWorkspace(workspaceId, {
        email: email.trim(),
        name: name.trim() || undefined,
        level: access.level,
        admin: access.admin,
        capabilities: [],
        notify,
      });
      let warning: string | null = null;
      try {
        await roles.set(scope, created.user.id, role);
      } catch (e) {
        warning = t('workspaceRoleIncomplete', {
          who: created.user.name || created.user.email,
          workspace: workspaceName,
          reason: e instanceof Error ? e.message : t('errors.unknown'),
        });
      }
      onCreated(created, warning);
    } catch (e) {
      setError(failureText(e, msg('people.createUser.errors.createFailed')));
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="account-profile-page" data-workspace-create-user>
      <Link href={back.href} className="org-member-detail-back">
        <ArrowLeft size={14} />
        {back.label}
      </Link>

      <AccountPageHeader
        title={t('title')}
        subtitle={t('workspaceSubtitle', { workspace: workspaceName })}
        actions={
          <div className="org-member-detail-actions">
            <button
              type="button"
              onClick={onCancel}
              disabled={creating}
              className="org-settings-users-secondary-button"
              data-action="cancel"
            >
              {tc('cancel')}
            </button>
            <button
              type="button"
              onClick={() => void submit()}
              disabled={creating || !!loadError}
              className="org-settings-primary-button"
              data-action="create"
            >
              <UserPlus size={16} />
              {creating ? tc('creating') : t('title')}
            </button>
          </div>
        }
      />

      {(loadError || error) && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          <span role="alert">{text(loadError || error)}</span>
        </Notice>
      )}

      <AccountSectionCard padded stack>
        <div className="account-profile-form-grid">
          <div className="account-profile-field">
            <label className="account-profile-field-label" htmlFor="create-user-email">
              {tc('email')}
            </label>
            <input
              id="create-user-email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="name@company.com"
              className="account-profile-field-input"
              autoFocus={!email}
              data-field="email"
            />
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label" htmlFor="create-user-name">
              {t('fullName')}
            </label>
            <input
              id="create-user-name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={t('namePlaceholder')}
              className="account-profile-field-input"
              data-field="name"
            />
          </div>
        </div>
        <div className="account-profile-field" data-field="role">
          <span className="account-profile-field-label">{tc('role')}</span>
          <RoleEditor options={options} value={role} onChange={setRole} disabled={creating} />
        </div>
        <div className="account-profile-field" data-field="notify">
          <span className="account-profile-field-label">{t('invitation')}</span>
          <Checkbox
            label={t('notify')}
            checked={notify}
            onCheckedChange={setNotify}
            disabled={creating}
          />
          <p className="org-settings-footnote">{t('notifyNote')}</p>
        </div>
      </AccountSectionCard>
    </div>
  );
}
