import { useFormatter, useTranslations } from 'next-intl';
import { Check, Copy, Key, Trash2 } from 'lucide-react';
import { useText, type Text } from '@/i18n/message';
import {
  ApiKey,
  ApiKeyAccess,
  CUSTOM_SCOPE_EXAMPLE,
  CreatedApiKey,
  EXPIRY_CHOICES,
  NAME_MAX_LENGTH,
  formatKeyDate,
  usageExamples,
} from '@/lib/api-keys';

/** What the create form holds; the page owns it. */
export type CreateFormValues = {
  name: string;
  expiresInDays: number;
  access: ApiKeyAccess;
  scopeText: string;
};

type CreateKeyFormProps = {
  values: CreateFormValues;
  pending: boolean;
  error: Text | null;
  onChange: (values: CreateFormValues) => void;
  onSubmit: () => void;
  onCancel: () => void;
};

export function CreateKeyForm({
  values,
  pending,
  error,
  onChange,
  onSubmit,
  onCancel,
}: CreateKeyFormProps) {
  const t = useTranslations('account.apiKeys');
  const tc = useTranslations('common');
  const text = useText();
  const canSubmit = !pending && values.name.trim().length > 0;
  return (
    <form
      className="account-api-keys-create-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (canSubmit) onSubmit();
      }}
    >
      <h3 className="account-api-keys-create-form-title">{t('create.title')}</h3>
      <div className="account-api-keys-create-form-row">
        <input
          type="text"
          value={values.name}
          maxLength={NAME_MAX_LENGTH}
          onChange={(event) => onChange({ ...values, name: event.target.value })}
          placeholder={t('create.namePlaceholder')}
          aria-label={t('create.name')}
          className="account-api-keys-create-form-input"
        />
        <select
          value={values.expiresInDays}
          onChange={(event) => onChange({ ...values, expiresInDays: Number(event.target.value) })}
          aria-label={t('create.expiresAfter')}
          className="account-api-keys-create-form-select"
        >
          {EXPIRY_CHOICES.map((days) => (
            <option key={days} value={days}>
              {t('create.expiresIn', { days })}
            </option>
          ))}
        </select>
        <select
          value={values.access}
          onChange={(event) => onChange({ ...values, access: event.target.value as ApiKeyAccess })}
          aria-label={t('create.access')}
          className="account-api-keys-create-form-select"
        >
          <option value="full">{t('create.accessFull')}</option>
          <option value="read">{t('create.accessRead')}</option>
          <option value="custom">{t('create.accessCustom')}</option>
        </select>
      </div>
      {values.access === 'custom' && (
        <div className="account-api-keys-create-form-scope">
          <label htmlFor="api-key-scope" className="account-api-keys-create-form-hint">
            {t.rich('create.scopeHint', {
              shape: '{ "effect": "Allow", "actions": [...], "resources": [...] }',
              code: (chunks) => <code>{chunks}</code>,
            })}
          </label>
          <textarea
            id="api-key-scope"
            value={values.scopeText}
            onChange={(event) => onChange({ ...values, scopeText: event.target.value })}
            placeholder={CUSTOM_SCOPE_EXAMPLE}
            rows={6}
            spellCheck={false}
            className="account-api-keys-create-form-textarea"
          />
        </div>
      )}
      {error && (
        <p role="alert" className="account-api-keys-error">
          {text(error)}
        </p>
      )}
      <div className="account-api-keys-create-form-row">
        <button
          type="submit"
          disabled={!canSubmit}
          className="account-api-keys-create-form-submit"
        >
          {pending ? tc('creating') : tc('create')}
        </button>
        <button
          type="button"
          onClick={onCancel}
          disabled={pending}
          className="account-api-keys-create-form-cancel"
        >
          {tc('cancel')}
        </button>
      </div>
    </form>
  );
}

type SecretPanelProps = {
  created: CreatedApiKey;
  apiBase: string;
  copied: boolean;
  onCopy: () => void;
  onDismiss: () => void;
};

/** The key just made, shown once, with how to use it. */
export function SecretPanel({ created, apiBase, copied, onCopy, onDismiss }: SecretPanelProps) {
  const t = useTranslations('account.apiKeys.secret');
  const examples = usageExamples(created.secret, apiBase);
  return (
    <section className="account-api-keys-secret" aria-label={t('region')}>
      <h3 className="account-api-keys-secret-title">{t('title', { name: created.key.name })}</h3>
      <p role="alert" className="account-api-keys-secret-warning">
        {t('warning')}
      </p>
      <div className="account-api-keys-key-row">
        <code className="account-api-keys-secret-code">{created.secret}</code>
        <button
          type="button"
          onClick={onCopy}
          className="account-api-keys-icon-button"
          aria-label={t('copy')}
        >
          {copied ? (
            <Check size={14} className="account-api-keys-icon-button-copied" />
          ) : (
            <Copy size={14} />
          )}
        </button>
      </div>
      <p className="account-api-keys-usage-description">{t('bearer')}</p>
      <pre className="account-api-keys-usage-code">{examples.bearer}</pre>
      <p className="account-api-keys-usage-description">{t('exchange')}</p>
      <pre className="account-api-keys-usage-code">{examples.token}</pre>
      <button type="button" onClick={onDismiss} className="account-api-keys-create-form-cancel">
        {t('done')}
      </button>
    </section>
  );
}

type ApiKeysTableProps = {
  keys: ApiKey[];
  confirmingId: string | null;
  revokingId: string | null;
  onAskRevoke: (id: string) => void;
  onCancelRevoke: () => void;
  onRevoke: (id: string) => void;
};

export function ApiKeysTable({
  keys,
  confirmingId,
  revokingId,
  onAskRevoke,
  onCancelRevoke,
  onRevoke,
}: ApiKeysTableProps) {
  const t = useTranslations('account.apiKeys');
  const tc = useTranslations('common');
  const format = useFormatter();
  if (keys.length === 0) {
    return (
      <div className="account-api-keys-empty">
        <Key size={32} className="account-api-keys-empty-icon" />
        <p className="account-api-keys-empty-text">{t('empty')}</p>
      </div>
    );
  }
  return (
    <table className="account-api-keys-table">
      <thead>
        <tr className="account-api-keys-table-head-row">
          <th className="account-api-keys-table-head-cell">{tc('name')}</th>
          <th className="account-api-keys-table-head-cell">{t('columns.key')}</th>
          <th className="account-api-keys-table-head-cell">{t('columns.access')}</th>
          <th className="account-api-keys-table-head-cell">{tc('created')}</th>
          <th className="account-api-keys-table-head-cell">{t('columns.lastUsed')}</th>
          <th className="account-api-keys-table-head-cell">{t('columns.expires')}</th>
          <th className="account-api-keys-table-head-cell account-api-keys-table-head-cell-actions">
            {tc('actions')}
          </th>
        </tr>
      </thead>
      <tbody>
        {keys.map((apiKey) => (
          <tr key={apiKey.id} className="account-api-keys-table-row">
            <td className="account-api-keys-table-cell account-api-keys-table-cell-name">
              {apiKey.name}
              <span
                className={`account-api-keys-status account-api-keys-status-${apiKey.status}`}
              >
                {t(`status.${apiKey.status}`)}
              </span>
            </td>
            <td className="account-api-keys-table-cell">
              <code className="account-api-keys-key-code">{apiKey.prefix}…</code>
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
              {t(`accessLabels.${apiKey.access}`)}
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
              {formatKeyDate(format, apiKey.created_at, '—')}
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
              {formatKeyDate(format, apiKey.last_used_at, t('never'))}
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
              {apiKey.status === 'revoked'
                ? t('revokedOn', { date: formatKeyDate(format, apiKey.revoked_at, '') }).trim()
                : formatKeyDate(format, apiKey.expires_at, t('never'))}
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-actions">
              {apiKey.status === 'revoked' ? null : confirmingId === apiKey.id ? (
                <span className="account-api-keys-confirm">
                  {t('revoke.confirm')}
                  <button
                    type="button"
                    onClick={() => onRevoke(apiKey.id)}
                    disabled={revokingId === apiKey.id}
                    className="account-api-keys-confirm-yes"
                  >
                    {revokingId === apiKey.id ? t('revoke.revoking') : t('revoke.action')}
                  </button>
                  <button
                    type="button"
                    onClick={onCancelRevoke}
                    disabled={revokingId === apiKey.id}
                    className="account-api-keys-create-form-cancel"
                  >
                    {t('revoke.keep')}
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  onClick={() => onAskRevoke(apiKey.id)}
                  className="account-api-keys-icon-button account-api-keys-icon-button-delete"
                  aria-label={t('revoke.label', { name: apiKey.name })}
                >
                  <Trash2 size={16} />
                </button>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
