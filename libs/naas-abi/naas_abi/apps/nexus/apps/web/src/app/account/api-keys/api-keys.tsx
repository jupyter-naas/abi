'use client';

import { useCallback, useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Plus } from 'lucide-react';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import {
  ApiKey,
  ApiKeysError,
  CreatedApiKey,
  DEFAULT_EXPIRY_DAYS,
  MAX_ACTIVE_KEYS,
  activeKeyCount,
  createApiKey,
  listApiKeys,
  parseScopeJson,
  revokeApiKey,
} from '@/lib/api-keys';
import { getApiUrl } from '@/lib/config';
import { AccountPageHeader } from '../components/account-page-header';
import { AccountSectionCard } from '../components/account-section-card';
import { ApiKeysTable, CreateFormValues, CreateKeyForm, SecretPanel } from './api-keys-view';
import './api-keys.css';

const EMPTY_FORM: CreateFormValues = {
  name: '',
  expiresInDays: DEFAULT_EXPIRY_DAYS,
  access: 'full',
  scopeText: '',
};

/** The API's words for a failure, else ours (a browser's network error speaks no one's language). */
function messageOf(error: unknown, fallback: Message): Text {
  return error instanceof ApiKeysError ? error.text : fallback;
}

export default function ApiKeysPage() {
  const t = useTranslations('account.apiKeys');
  const tc = useTranslations('common');
  const text = useText();
  const [keys, setKeys] = useState<ApiKey[] | null>(null);
  const [loadError, setLoadError] = useState<Text | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [form, setForm] = useState<CreateFormValues>(EMPTY_FORM);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<Text | null>(null);
  // The key just made: its secret lives in memory until dismissed, never in storage.
  const [created, setCreated] = useState<CreatedApiKey | null>(null);
  const [copied, setCopied] = useState(false);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [revokingId, setRevokingId] = useState<string | null>(null);
  const [revokeError, setRevokeError] = useState<Text | null>(null);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setKeys(await listApiKeys());
    } catch (error) {
      setLoadError(messageOf(error, msg('account.apiKeys.errors.load')));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleCreate = async () => {
    setCreateError(null);
    let scope;
    if (form.access === 'custom') {
      const parsed = parseScopeJson(form.scopeText);
      if (!parsed.ok) {
        setCreateError(parsed.error);
        return;
      }
      scope = parsed.scope;
    }
    setCreating(true);
    try {
      const result = await createApiKey({
        name: form.name,
        expiresInDays: form.expiresInDays,
        access: form.access,
        scope,
      });
      setCreated(result);
      setCopied(false);
      setShowCreate(false);
      setForm(EMPTY_FORM);
      setKeys((current) => [result.key, ...(current ?? [])]);
    } catch (error) {
      setCreateError(messageOf(error, msg('account.apiKeys.errors.create')));
    } finally {
      setCreating(false);
    }
  };

  const handleCopy = async () => {
    if (!created) return;
    try {
      await navigator.clipboard.writeText(created.secret);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  const handleRevoke = async (id: string) => {
    setRevokeError(null);
    setRevokingId(id);
    try {
      const revoked = await revokeApiKey(id);
      setKeys((current) => (current ?? []).map((key) => (key.id === id ? revoked : key)));
      setConfirmingId(null);
    } catch (error) {
      setRevokeError(messageOf(error, msg('account.apiKeys.errors.revoke')));
    } finally {
      setRevokingId(null);
    }
  };

  const atLimit = keys !== null && activeKeyCount(keys) >= MAX_ACTIVE_KEYS;

  return (
    <div className="account-api-keys-page">
      <AccountPageHeader
        title={t('title')}
        subtitle={t('subtitle')}
        actions={
          <button
            onClick={() => {
              setCreateError(null);
              setShowCreate(true);
            }}
            disabled={atLimit}
            title={atLimit ? t('atLimit', { max: MAX_ACTIVE_KEYS }) : undefined}
            className="account-api-keys-create-button"
          >
            <Plus size={16} />
            {t('createKey')}
          </button>
        }
      />

      {created && (
        <SecretPanel
          created={created}
          apiBase={getApiUrl()}
          copied={copied}
          onCopy={() => void handleCopy()}
          onDismiss={() => setCreated(null)}
        />
      )}

      {showCreate && (
        <AccountSectionCard padded>
          <CreateKeyForm
            values={form}
            pending={creating}
            error={createError}
            onChange={setForm}
            onSubmit={() => void handleCreate()}
            onCancel={() => {
              setShowCreate(false);
              setForm(EMPTY_FORM);
              setCreateError(null);
            }}
          />
        </AccountSectionCard>
      )}

      {revokeError && (
        <p role="alert" className="account-api-keys-error">
          {text(revokeError)}
        </p>
      )}

      <AccountSectionCard flush overflowHidden>
        {loadError ? (
          <div className="account-api-keys-empty">
            <p role="alert" className="account-api-keys-error">
              {text(loadError)}
            </p>
            <button onClick={() => void load()} className="account-api-keys-create-form-cancel">
              {tc('tryAgain')}
            </button>
          </div>
        ) : keys === null ? (
          <div className="account-api-keys-empty" aria-busy="true">
            <p className="account-api-keys-empty-text">{t('loading')}</p>
          </div>
        ) : (
          <ApiKeysTable
            keys={keys}
            confirmingId={confirmingId}
            revokingId={revokingId}
            onAskRevoke={setConfirmingId}
            onCancelRevoke={() => setConfirmingId(null)}
            onRevoke={(id) => void handleRevoke(id)}
          />
        )}
      </AccountSectionCard>

      <div className="account-api-keys-usage">
        <h3 className="account-api-keys-usage-title">{t('usage.title')}</h3>
        <p className="account-api-keys-usage-description">
          {t.rich('usage.description', { path: '/api/iam/token', code: (chunks) => <code>{chunks}</code> })}
        </p>
        <code className="account-api-keys-usage-code">
          curl -H "Authorization: Bearer abi_pk_your_api_key" \<br />
          &nbsp;&nbsp;{getApiUrl().replace(/\/+$/, '')}/api/workspaces
        </code>
      </div>
    </div>
  );
}
