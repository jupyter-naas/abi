'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useTranslations } from 'next-intl';
import { msg, useText, UserError, type Text } from '@/i18n/message';
import { AlertCircle, ArrowLeft, Camera, Mail, UserPlus, X } from 'lucide-react';
import { Ltr } from '@/components/ui/ltr';
import { Checkbox } from '@/components/ui/checkbox';
import { CapabilityGroupPicker, type CapabilityGroupsAt } from '@/components/invitations/invite-policy-picker';
import { useInviteProviders } from '@/components/invitations/use-invite-providers';
import { failureText, providerHint } from '@/lib/invitations';
import {
  LEVELS,
  createPeopleApi,
  usePersonLevelLabel,
  looksLikeEmail,
  type CapabilityGroup,
  type CreatedPerson,
  type Level,
  type PeopleApi,
  type PeopleProfile,
} from '@/lib/people';
import { AccountPageHeader } from '@/app/account/components/account-page-header';
import { AccountSectionCard } from '@/app/account/components/account-section-card';
import { Notice } from '@/components/ui/notice';
// The creation pages' buttons: Cancel (secondary) then Create (primary, faded until it may create).
import '@/app/organizations/[orgId]/settings/users/users.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import {
  PROFILE_FIELDS,
  createUserRequest,
  initialOrganizationId,
  organizationReadOnly,
  selectedOrganization,
  type CreateUserDraft,
  type CreateUserRequest,
  type OrganizationProp,
  type WorkspaceChoice,
} from './create-user-form-model';
import { RoleEditor } from './role-editor';
import {
  createMemberRolesApi,
  defaultRole,
  roleProblem,
  type MemberRolesApi,
  type RoleOptions,
  type RoleSelection,
} from '@/lib/member-roles';
import '@/app/account/profile/profile.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/organizations/[orgId]/settings/users/users.css';

const BIO_MAX_LENGTH = 2000;
const AVATAR_TYPES = ['image/png', 'image/jpeg', 'image/jpg', 'image/gif', 'image/webp'];
const AVATAR_MAX_BYTES = 2 * 1024 * 1024;

async function uploadOrganizationAvatar(organizationId: string, userId: string, file: File): Promise<void> {
  const { useOrganizationStore } = await import('@/stores/organization');
  await useOrganizationStore.getState().uploadMemberAvatar(organizationId, userId, file);
}

export type CreateUserFormProps = {
  /** The organization: fixed (read-only), or picked among choices. */
  organization: OrganizationProp;
  /** The workspace the person joins, shown read-only (Workspace settings › Members › New). */
  attachedWorkspace?: WorkspaceChoice;
  /** The organization page: the org admin toggle and the organization's workspaces to pick. */
  organizationRoute: boolean;
  prefill?: { email?: string; name?: string };
  subtitle: string;
  back: { href: string; label: string };
  /**
   * After the person is created (or linked): navigate, or return a message to show (the form
   * is then emptied for the next one): a text, or a message of the catalog.
   */
  onCreated: (created: CreatedPerson, request: CreateUserRequest) => Text | void | Promise<Text | void>;
  onCancel: () => void;
  /** The caller may not list the organization's workspaces (the org page leaves then). */
  onForbidden?: () => void;
  /** Tests pass fakes. */
  api?: Pick<PeopleApi, 'createInWorkspace' | 'createInOrganization'>;
  uploadAvatar?: (organizationId: string, userId: string, file: File) => Promise<void>;
  loadCapabilities?: (at: CapabilityGroupsAt) => Promise<CapabilityGroup[]>;
  /** The organization route's Role (tests pass a fake). */
  rolesApi?: Pick<MemberRolesApi, 'options' | 'set'>;
};

function emptyDraft(prefill?: { email?: string; name?: string }): CreateUserDraft {
  return {
    email: prefill?.email ?? '',
    name: prefill?.name ?? '',
    level: 'member',
    orgAdmin: false,
    workspaces: [],
    attachedAdmin: false,
    capabilities: [],
    profile: {},
  };
}

/**
 * Create user: the form Organization settings › Users › New and Workspace settings › Members ›
 * New share. The person is created at once (invited until they first sign in), or linked when
 * the email already has an account; the answer is the same either way. One request carries their
 * level (in all their workspaces), the org admin toggle, every workspace with "admin", and the
 * capability groups (#1589).
 */
export function CreateUserForm({
  organization,
  attachedWorkspace,
  organizationRoute,
  prefill,
  subtitle,
  back,
  onCreated,
  onCancel,
  api,
  uploadAvatar = uploadOrganizationAvatar,
  loadCapabilities,
  rolesApi,
}: CreateUserFormProps) {
  const t = useTranslations('people.createUser');
  const tc = useTranslations('common');
  const text = useText();
  const levelLabel = usePersonLevelLabel();
  const client = useMemo(() => api ?? createPeopleApi(), [api]);
  const roles = useMemo(() => rolesApi ?? createMemberRolesApi(), [rolesApi]);
  const [roleOptions, setRoleOptions] = useState<RoleOptions>({ groups: [], policies: [] });
  const [role, setRole] = useState<RoleSelection>({ groups: [], policies: [] });
  const providers = useInviteProviders(true);
  const [draft, setDraft] = useState<CreateUserDraft>(() => emptyDraft(prefill));
  const [organizationId, setOrganizationId] = useState<string | null>(() => initialOrganizationId(organization));
  const [error, setError] = useState<Text>('');
  const [notice, setNotice] = useState<Text>('');
  const [creating, setCreating] = useState(false);
  const [notify, setNotify] = useState(true);
  const [avatarFile, setAvatarFile] = useState<File | null>(null);
  const [avatarPreview, setAvatarPreview] = useState('');
  const fileInputRef = useRef<HTMLInputElement>(null);

  // The org route: the org admin toggle, the organization's workspaces to pick, an org picture.
  const org = selectedOrganization(organization, organizationId);
  const capabilitiesAt: CapabilityGroupsAt | null = organizationRoute
    ? organizationId
      ? { organizationId }
      : null
    : attachedWorkspace
      ? { workspaceId: attachedWorkspace.id }
      : null;

  useEffect(() => {
    if (!avatarFile) {
      setAvatarPreview('');
      return;
    }
    const url = URL.createObjectURL(avatarFile);
    setAvatarPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [avatarFile]);

  // The organization's Role: its people group and Members to start with (read again when the
  // organization picked changes).
  useEffect(() => {
    setRoleOptions({ groups: [], policies: [] });
    setRole({ groups: [], policies: [] });
    if (!organizationRoute || !organizationId) return;
    let live = true;
    roles
      .options({ kind: 'organization', id: organizationId })
      .then((found) => {
        if (!live) return;
        setRoleOptions(found);
        setRole(defaultRole(found));
      })
      .catch((e: unknown) => live && setError(failureText(e, msg('people.createUser.errors.loadRoles'))));
    return () => {
      live = false;
    };
  }, [roles, organizationRoute, organizationId]);

  const emailValid = looksLikeEmail(draft.email);
  const showAvatar = organizationRoute;

  const set =
    (field: 'email' | 'name') => (event: React.ChangeEvent<HTMLInputElement>) =>
      setDraft((current) => ({ ...current, [field]: event.target.value }));
  const setProfile =
    (field: keyof PeopleProfile) => (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      const value = field === 'bio' ? event.target.value.slice(0, BIO_MAX_LENGTH) : event.target.value;
      setDraft((current) => ({ ...current, profile: { ...current.profile, [field]: value } }));
    };

  const pickAvatar = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    if (!AVATAR_TYPES.includes(file.type)) {
      setError(msg('people.createUser.errors.avatarType'));
      return;
    }
    if (file.size > AVATAR_MAX_BYTES) {
      setError(msg('people.createUser.errors.avatarSize'));
      return;
    }
    setError('');
    setAvatarFile(file);
  };

  const handleCreate = async () => {
    // From the organization, the Role says their level and whether they are an org admin; the
    // rest of it (workspaces, groups, policies) is made once they are created.
    let asked = draft;
    if (organizationRoute) {
      const problem = roleProblem(roleOptions, role);
      if (problem) {
        setError(problem);
        return;
      }
      const chosen = roleOptions.groups.filter((g) => role.groups.includes(g.id));
      const level = chosen.find((g) => g.kind === 'level')?.level ?? 'member';
      asked = {
        ...draft,
        level,
        orgAdmin: chosen.some((g) => g.kind === 'admins'),
        workspaces: [],
        capabilities: [],
      };
    }
    const built = createUserRequest(
      { ...asked, provider: providers.providerToSend() },
      { organization, organizationId, attachedWorkspace, organizationRoute }
    );
    if (!built.ok) {
      setError(built.error);
      return;
    }
    const request: CreateUserRequest =
      built.request.route === 'workspace'
        ? { ...built.request, body: { ...built.request.body, notify } }
        : { ...built.request, body: { ...built.request.body, notify } };
    setError('');
    setNotice('');
    setCreating(true);
    try {
      const created =
        request.route === 'workspace'
          ? await client.createInWorkspace(request.workspaceId, request.body)
          : await client.createInOrganization(request.organizationId, request.body);
      if (request.route === 'organization') {
        try {
          await roles.set({ kind: 'organization', id: request.organizationId }, created.user.id, role);
        } catch (err) {
          throw new UserError(
            msg('people.createUser.errors.roleIncomplete', {
              reason: err instanceof Error ? err.message : t('errors.unknown'),
            })
          );
        }
      }
      // The org picture needs someone of the organization's directory.
      if (avatarFile && request.route === 'organization' && created.member) {
        try {
          await uploadAvatar(request.organizationId, created.user.id, avatarFile);
        } catch (err) {
          throw new UserError(
            msg('people.createUser.errors.avatarFailed', {
              reason: err instanceof Error ? err.message : t('errors.unknown'),
            })
          );
        }
      }
      const message = await onCreated(created, request);
      if (message) {
        setNotice(message);
        setDraft(emptyDraft());
        setAvatarFile(null);
        setRole(defaultRole(roleOptions));
      }
    } catch (err) {
      setError(failureText(err, msg('people.createUser.errors.createFailed')));
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="account-profile-page" data-create-user-form>
      <Link href={back.href} className="org-member-detail-back">
        <ArrowLeft size={14} />
        {back.label}
      </Link>

      <AccountPageHeader
        title={t('title')}
        subtitle={subtitle}
        actions={
          <div className="org-member-detail-actions">
            <button type="button" onClick={onCancel} className="org-settings-users-secondary-button" data-action="cancel">
              {tc('cancel')}
            </button>
            <button
              type="button"
              onClick={() => void handleCreate()}
              disabled={!emailValid || creating}
              className="org-settings-primary-button"
              data-action="create"
            >
              <UserPlus size={16} />
              {creating ? t('creating') : t('title')}
            </button>
          </div>
        }
      />

      {error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          <span role="alert">{text(error)}</span>
        </Notice>
      )}

      {notice && (
        <div className="org-settings-users-alert" role="status">
          <Mail size={16} />
          <span>{text(notice)}</span>
        </div>
      )}

      {providerHint(providers.chosen) && <p className="org-settings-footnote">{text(providerHint(providers.chosen))}</p>}

      {showAvatar && (
        <div className="account-profile-avatar-section">
          <div className="account-profile-avatar-wrapper">
            <input
              ref={fileInputRef}
              type="file"
              accept={AVATAR_TYPES.join(',')}
              onChange={pickAvatar}
              className="account-profile-avatar-input"
            />
            {avatarPreview ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={avatarPreview} alt="" className="account-profile-avatar-image" />
            ) : (
              <div className="account-profile-avatar-placeholder">
                {(draft.name || draft.email || '?').charAt(0).toUpperCase()}
              </div>
            )}
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={creating}
              className="account-profile-avatar-upload-button"
              title={t('chooseAvatar')}
            >
              <Camera size={16} />
            </button>
          </div>
          <div>
            <h3 className="account-profile-avatar-info-name">{draft.name.trim() || t('newUser')}</h3>
            <p className="account-profile-avatar-info-email">{draft.email.trim()}</p>
            <p className="account-profile-avatar-info-hint">
              {t('avatarHint')}
            </p>
            {avatarFile ? (
              <button type="button" onClick={() => setAvatarFile(null)} className="account-profile-avatar-remove-button">
                <X size={12} />
                {t('removeAvatar')}
              </button>
            ) : null}
          </div>
        </div>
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
              value={draft.email}
              onChange={set('email')}
              placeholder="name@company.com"
              className="account-profile-field-input"
              autoFocus={!draft.email}
            />
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label" htmlFor="create-user-name">
              {t('fullName')}
            </label>
            <input
              id="create-user-name"
              type="text"
              value={draft.name}
              onChange={set('name')}
              placeholder={t('namePlaceholder')}
              className="account-profile-field-input"
            />
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label" htmlFor="create-user-org">
              {tc('organization')}
            </label>
            {organizationReadOnly(organization) ? (
              <input
                id="create-user-org"
                type="text"
                value={org?.name || org?.id || t('noOrganization')}
                readOnly
                aria-readonly
                className="account-profile-field-input"
                data-field="organization"
              />
            ) : (
              <select
                id="create-user-org"
                value={organizationId ?? ''}
                onChange={(event) => {
                  setOrganizationId(event.target.value || null);
                  setDraft((current) => ({ ...current, workspaces: [] }));
                }}
                className="account-profile-field-input"
                data-field="organization"
              >
                {'choices' in organization &&
                  organization.choices.map((choice) => (
                    <option key={choice.id} value={choice.id}>
                      {choice.name}
                    </option>
                  ))}
              </select>
            )}
          </div>
          {!organizationRoute && (
          <div className="account-profile-field">
            <label className="account-profile-field-label" htmlFor="create-user-level">
              {t('level')}
            </label>
            <select
              id="create-user-level"
              value={draft.level}
              onChange={(event) => setDraft((current) => ({ ...current, level: event.target.value as Level }))}
              className="account-profile-field-input"
              data-field="level"
            >
              {LEVELS.map((level) => (
                <option key={level} value={level}>
                  {levelLabel(level)}
                </option>
              ))}
            </select>
            <p className="org-settings-footnote" data-level-note>
              {t('levelNote')}
            </p>
          </div>
          )}
          {attachedWorkspace && (
            <div className="account-profile-field" data-field="workspace-admin">
              <span className="account-profile-field-label">{tc('workspace')}</span>
              <Checkbox
                label={t('adminOf', { name: attachedWorkspace.name })}
                checked={draft.attachedAdmin}
                onCheckedChange={(on) => setDraft((current) => ({ ...current, attachedAdmin: on }))}
                disabled={creating}
              />
            </div>
          )}
          {providers.choosable && (
            <div className="account-profile-field">
              <label className="account-profile-field-label" htmlFor="create-user-provider">
                {tc('identityProvider')}
              </label>
              <select
                id="create-user-provider"
                value={providers.picked ?? ''}
                onChange={(event) => providers.setPicked(event.target.value)}
                className="account-profile-field-input"
              >
                {providers.known.providers.map((provider) => (
                  <option key={provider.name} value={provider.name}>
                    {provider.display_name}
                  </option>
                ))}
              </select>
            </div>
          )}
          {PROFILE_FIELDS.map(({ field }) => (
            <div key={field} className="account-profile-field">
              <label className="account-profile-field-label" htmlFor={`create-user-${field}`}>
                {t(`profile.${field}`)}
              </label>
              <input
                id={`create-user-${field}`}
                type="text"
                value={draft.profile[field] ?? ''}
                onChange={setProfile(field)}
                placeholder={t(`profile.${field}`)}
                className="account-profile-field-input"
              />
            </div>
          ))}
        </div>
        <div className="account-profile-field">
          <div className="account-profile-bio-header">
            <label className="account-profile-field-label" htmlFor="create-user-bio">
              {t('bio')}
            </label>
            <span className="account-profile-bio-count">
              <Ltr>{(draft.profile.bio ?? '').length} / {BIO_MAX_LENGTH}</Ltr>
            </span>
          </div>
          <textarea
            id="create-user-bio"
            value={draft.profile.bio ?? ''}
            onChange={setProfile('bio')}
            placeholder={t('bioPlaceholder')}
            rows={6}
            maxLength={BIO_MAX_LENGTH}
            className="account-profile-field-textarea"
          />
        </div>
        {organizationRoute ? (
          <div className="account-profile-field" data-field="role">
            <span className="account-profile-field-label">{tc('role')}</span>
            <RoleEditor options={roleOptions} value={role} onChange={setRole} disabled={creating} />
            <p className="org-settings-footnote">
              {t('roleNote')}
            </p>
          </div>
        ) : (
          <CapabilityGroupPicker
            at={capabilitiesAt}
            value={draft.capabilities}
            onChange={(capabilities) => setDraft((current) => ({ ...current, capabilities }))}
            disabled={creating}
            {...(loadCapabilities ? { load: loadCapabilities } : {})}
          />
        )}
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
