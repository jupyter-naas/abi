'use client';

import { useMemo, useState, useRef } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { Camera, Save, X, RefreshCw } from 'lucide-react';
import { toast } from '@/components/ui/toast';
import { msg } from '@/i18n/message';
import { getApiUrl } from '@/lib/config';
import { usePageDraft } from '@/hooks/use-page-state';
import { useAuthStore, type User } from '@/stores/auth';
import { AccountPageHeader } from '../components/account-page-header';
import { AccountSectionCard } from '../components/account-section-card';
import './profile.css';

const BIO_MAX_LENGTH = 2000;

/** What the form edits, as the server last said (`authUser`). */
type ProfileFields = {
  name: string;
  organization: string;
  job_title: string;
  bio: string;
  linkedin_url: string;
  github_handle: string;
};

const EMPTY_PROFILE: ProfileFields = {
  name: '',
  organization: '',
  job_title: '',
  bio: '',
  linkedin_url: '',
  github_handle: '',
};

export function profileFields(user: User): ProfileFields {
  return {
    name: user.name || '',
    organization: user.organization || '',
    job_title: user.job_title || '',
    bio: user.bio || '',
    linkedin_url: user.linkedin_url || '',
    github_handle: user.github_handle || '',
  };
}

/** The unsaved profile edits: kept for a return to the page, never overwritten by a refresh of the user. */
const PROFILE_DRAFT = { scope: 'account', page: 'profile' };

type FastApiValidationError = {
  loc?: (string | number)[];
  msg?: string;
};

/** What the API said went wrong (as received), or null when it said nothing readable. */
function formatApiError(err: unknown): string | null {
  if (!err || typeof err !== 'object') return null;
  const detail = (err as { detail?: unknown }).detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const messages = (detail as FastApiValidationError[])
      .map((d) => {
        const field = Array.isArray(d?.loc)
          ? d.loc.filter((p) => p !== 'body').join('.')
          : '';
        return field ? `${field}: ${d?.msg ?? ''}`.trim() : (d?.msg ?? '');
      })
      .filter(Boolean);
    if (messages.length) return messages.join('\n');
  }
  return null;
}

export default function ProfilePage() {
  const t = useTranslations('account.profile');
  const tc = useTranslations('common');
  const format = useFormatter();
  const authUser = useAuthStore((s) => s.user);
  const setUser = useAuthStore((s) => s.setUser);
  // The server's snapshot is the user as the store holds it; the edits are a draft over it, so
  // a background refresh of the user updates the fields not edited and never the edited ones.
  const server = useMemo(() => (authUser ? profileFields(authUser) : null), [authUser]);
  const draft = usePageDraft(PROFILE_DRAFT, server);
  const { name, organization, job_title: jobTitle, bio, linkedin_url: linkedinUrl, github_handle: githubHandle } =
    draft.values ?? EMPTY_PROFILE;
  const email = authUser?.email || '';
  const avatarUrl = authUser?.avatar || '';
  const [saved, setSaved] = useState(false);
  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleAvatarUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;

    const validTypes = ['image/png', 'image/jpeg', 'image/jpg', 'image/gif', 'image/webp'];
    if (!validTypes.includes(file.type)) {
      toast.error(msg('account.profile.avatar.notImage'), msg('account.profile.avatar.notImageDetail'));
      return;
    }

    if (file.size > 2 * 1024 * 1024) {
      toast.error(msg('account.profile.avatar.tooLarge'), msg('account.profile.avatar.tooLargeDetail'));
      return;
    }

    setUploading(true);
    try {
      const { authFetch } = await import('@/stores/auth');
      const formData = new FormData();
      formData.append('file', file);

      const response = await authFetch(
        `/api/auth/upload-avatar`,
        {
          method: 'POST',
          body: formData,
        }
      );

      if (response.ok) {
        const data = await response.json();
        const fullUrl = `${getApiUrl()}${data.avatar_url}`;
        if (authUser) {
          setUser({ ...authUser, avatar: fullUrl });
        }
      } else {
        const error = await response.json().catch(() => ({}));
        toast.error(msg('account.profile.avatar.uploadFailed'), formatApiError(error) ?? msg('account.profile.unknownError'));
      }
    } catch (error) {
      console.error('Upload error:', error);
      toast.error(msg('account.profile.avatar.uploadError'));
    } finally {
      setUploading(false);
      if (event.target) {
        event.target.value = '';
      }
    }
  };

  const handleAvatarRemove = async () => {
    if (!avatarUrl) return;
    try {
      const { authFetch } = await import('@/stores/auth');
      const response = await authFetch('/api/auth/avatar', { method: 'DELETE' });
      if (response.ok) {
        if (authUser) {
          setUser({ ...authUser, avatar: undefined });
        }
      } else {
        const error = await response.json().catch(() => ({}));
        toast.error(msg('account.profile.avatar.removeFailed'), formatApiError(error) ?? msg('account.profile.unknownError'));
      }
    } catch (error) {
      console.error('Remove avatar error:', error);
      toast.error(msg('account.profile.avatar.removeError'));
    }
  };

  const handleSave = async () => {
    try {
      const { authFetch } = await import('@/stores/auth');
      const payload: Record<string, string> = {};
      const trimmedName = name.trim();
      if (trimmedName) payload.name = trimmedName;
      payload.organization = organization.trim();
      payload.job_title = jobTitle.trim();
      payload.bio = bio.trim();
      payload.linkedin_url = linkedinUrl.trim();
      payload.github_handle = githubHandle.trim();

      const response = await authFetch('/api/auth/me', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        toast.error(msg('account.profile.saveFailed'), formatApiError(err) ?? msg('account.profile.unknownError'));
        return;
      }

      const updated = await response.json();
      const normalizeAvatar = (a?: string) =>
        a && a.startsWith('/') ? `${getApiUrl()}${a}` : a;
      if (authUser) {
        setUser({
          ...authUser,
          name: updated.name,
          email: updated.email,
          avatar: normalizeAvatar(updated.avatar),
          organization: updated.organization,
          job_title: updated.job_title,
          bio: updated.bio,
          linkedin_url: updated.linkedin_url ?? undefined,
          github_handle: updated.github_handle ?? undefined,
        });
      }
      draft.discard();
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (e) {
      console.error(e);
      toast.error(msg('account.profile.saveFailed'));
    }
  };

  return (
    <div className="account-profile-page">
      <AccountPageHeader
        title={tc('profile')}
        subtitle={t('subtitle')}
        actions={
          <button
            type="button"
            onClick={handleSave}
            // Faded until something changes, as Organization › General's Save.
            disabled={draft.dirty.length === 0}
            className={
              saved
                ? 'account-profile-save-button account-profile-save-button-saved'
                : 'account-profile-save-button'
            }
          >
            <Save size={16} />
            {saved ? tc('savedBang') : t('save')}
          </button>
        }
      />

      {draft.dirty.length > 0 ? (
        <div className="account-profile-draft" role="status">
          <p className="account-profile-draft-text">
            {draft.conflicts.length > 0
              ? t('draft.conflicts', {
                  fields: format.list(draft.conflicts.map((field) => t(`fields.${field}`))),
                })
              : tc('unsavedChanges')}
          </p>
          <button type="button" onClick={draft.discard} className="account-profile-draft-discard">
            {tc('discardChanges')}
          </button>
        </div>
      ) : null}

      <div className="account-profile-avatar-section">
        <div className="account-profile-avatar-wrapper">
          <input
            ref={fileInputRef}
            type="file"
            accept="image/png,image/jpeg,image/jpg,image/gif,image/webp"
            onChange={handleAvatarUpload}
            className="account-profile-avatar-input"
          />
          {avatarUrl ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={avatarUrl}
              alt={name}
              className="account-profile-avatar-image"
            />
          ) : (
            <div className="account-profile-avatar-placeholder">
              {name.charAt(0).toUpperCase()}
            </div>
          )}
          <button
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
            className="account-profile-avatar-upload-button"
            title={t('avatar.upload')}
          >
            {uploading ? (
              <RefreshCw size={16} className="account-profile-avatar-upload-button-spin" />
            ) : (
              <Camera size={16} />
            )}
          </button>
        </div>
        <div>
          <h3 className="account-profile-avatar-info-name">{name}</h3>
          <p className="account-profile-avatar-info-email">{email}</p>
          <p className="account-profile-avatar-info-hint">
            {t('avatar.hint')}
          </p>
          {avatarUrl && (
            <button
              onClick={handleAvatarRemove}
              className="account-profile-avatar-remove-button"
            >
              <X size={12} />
              {t('avatar.remove')}
            </button>
          )}
        </div>
      </div>

      <AccountSectionCard padded stack>
        <div className="account-profile-form-grid">
          <div className="account-profile-field">
            <label className="account-profile-field-label">{t('fields.name')}</label>
            <input
              type="text"
              value={name}
              onChange={(e) => draft.set({ name: e.target.value })}
              className="account-profile-field-input"
            />
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label">{tc('email')}</label>
            <input
              type="email"
              value={email}
              readOnly
              aria-readonly="true"
              className="account-profile-field-input account-profile-field-input-readonly"
            />
            <p className="account-profile-field-hint">
              {t('emailHint')}
            </p>
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label">{tc('organization')}</label>
            <input
              type="text"
              value={organization}
              onChange={(e) => draft.set({ organization: e.target.value })}
              placeholder={t('placeholders.organization')}
              className="account-profile-field-input"
            />
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label">{t('fields.job_title')}</label>
            <input
              type="text"
              value={jobTitle}
              onChange={(e) => draft.set({ job_title: e.target.value })}
              placeholder={t('placeholders.jobTitle')}
              className="account-profile-field-input"
            />
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label">{t('fields.linkedin_url')}</label>
            <input
              type="url"
              value={linkedinUrl}
              onChange={(e) => draft.set({ linkedin_url: e.target.value })}
              placeholder={t('placeholders.linkedin')}
              className="account-profile-field-input"
            />
          </div>
          <div className="account-profile-field">
            <label className="account-profile-field-label">{t('fields.github_handle')}</label>
            <input
              type="text"
              value={githubHandle}
              onChange={(e) => draft.set({ github_handle: e.target.value })}
              placeholder={t('placeholders.github')}
              className="account-profile-field-input"
            />
          </div>
        </div>
        <div className="account-profile-field">
          <div className="account-profile-bio-header">
            <label className="account-profile-field-label">{t('fields.bio')}</label>
            <span
              className={
                bio.length > BIO_MAX_LENGTH
                  ? 'account-profile-bio-count account-profile-bio-count-over'
                  : 'account-profile-bio-count'
              }
            >
              {t('bioCount', { count: bio.length, max: BIO_MAX_LENGTH })}
            </span>
          </div>
          <textarea
            value={bio}
            onChange={(e) => draft.set({ bio: e.target.value.slice(0, BIO_MAX_LENGTH) })}
            placeholder={t('placeholders.bio')}
            rows={12}
            maxLength={BIO_MAX_LENGTH}
            className="account-profile-field-textarea"
          />
        </div>
      </AccountSectionCard>
      {/* No API deletes one's own account: say who does. */}
      <p className="account-profile-deletion-note" data-account-deletion-note="">
        {t('deletionNote')}
      </p>
    </div>
  );
}
