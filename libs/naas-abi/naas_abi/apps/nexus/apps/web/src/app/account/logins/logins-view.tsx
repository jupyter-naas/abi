import { ArrowDown, ArrowUp, KeyRound, Pencil, RefreshCw, Trash2 } from 'lucide-react';
import type { FormEvent } from 'react';
import { useTranslations } from 'next-intl';
import { msg, translate, useText } from '@/i18n/message';
import {
  type Acknowledgement,
  type Login,
  MAX_LOGIN_NAME,
  MAX_TOKEN,
  ORGANISATION,
  extraUsageLabel,
  formatReadAt,
  formatReset,
  formatUtilization,
  loginStateText,
  windowLabel,
} from '@/lib/agent-logins';

export const SETUP_INSTRUCTION =
  msg('account.logins.setupInstruction');
export const NO_USAGE = msg('account.logins.noUsage');

/** The usage of a login: each window with its reset, extra usage, the reading's age. */
export function LoginUsage({ login, now }: { login: Login; now?: number }) {
  const t = useTranslations('account.logins');
  const text = useText();
  if (!login.usage_available) {
    return <span className="account-logins-muted">{text(NO_USAGE)}</span>;
  }
  if (!login.usage) {
    return <span className="account-logins-muted">{t('notRead')}</span>;
  }
  const extra = extraUsageLabel(login.usage.extra_usage);
  return (
    <div className="account-logins-usage">
      {login.usage.windows.map((window) => (
        <div key={window.name} className="account-logins-window">
          <span className="account-logins-window-name">{windowLabel(window.name)}</span>
          <span className="account-logins-meter" aria-hidden="true">
            <span
              className="account-logins-meter-fill"
              style={{ width: `${Math.min(100, Math.max(0, window.utilization))}%` }}
            />
          </span>
          <span>{formatUtilization(window.utilization)}</span>
          <span className="account-logins-muted">{formatReset(window.resets_at, now)}</span>
        </div>
      ))}
      <span className="account-logins-muted">
        {[extra, formatReadAt(login.usage.read_at, now)].filter(Boolean).join(' · ')}
      </span>
    </div>
  );
}

export type Editing = { id: string; what: 'rename' | 'replace' } | null;

type LoginsTableProps = {
  logins: Login[];
  editing: Editing;
  confirmingId: string | null;
  busyId: string | null;
  onEdit: (editing: Editing) => void;
  onAskRemove: (id: string) => void;
  onCancelRemove: () => void;
  onRemove: (id: string) => void;
  onRefresh: (id: string) => void;
  onRename: (id: string, name: string) => void;
  onReplace: (id: string, token: string) => void;
  now?: number;
};

/** A form field's value, by name, from a submit. */
function field(event: FormEvent<HTMLFormElement>, name: string): string {
  const input = event.currentTarget.elements.namedItem(name) as HTMLInputElement | null;
  return input?.value ?? '';
}

export function LoginsTable({
  logins,
  editing,
  confirmingId,
  busyId,
  onEdit,
  onAskRemove,
  onCancelRemove,
  onRemove,
  onRefresh,
  onRename,
  onReplace,
  now,
}: LoginsTableProps) {
  const t = useTranslations('account.logins');
  const tCommon = useTranslations('common');
  if (logins.length === 0) {
    return (
      <div className="account-api-keys-empty">
        <KeyRound size={32} className="account-api-keys-empty-icon" />
        <p className="account-api-keys-empty-text">{t('empty')}</p>
      </div>
    );
  }
  return (
    <table className="account-api-keys-table">
      <thead>
        <tr className="account-api-keys-table-head-row">
          <th className="account-api-keys-table-head-cell">{tCommon('name')}</th>
          <th className="account-api-keys-table-head-cell">{t('columns.state')}</th>
          <th className="account-api-keys-table-head-cell">{t('columns.usage')}</th>
          <th className="account-api-keys-table-head-cell account-api-keys-table-head-cell-actions">
            {tCommon('actions')}
          </th>
        </tr>
      </thead>
      <tbody>
        {logins.map((login) => {
          const busy = busyId === login.id;
          const renaming = editing?.id === login.id && editing.what === 'rename';
          const replacing = editing?.id === login.id && editing.what === 'replace';
          return (
            <tr key={login.id} className="account-api-keys-table-row">
              <td className="account-api-keys-table-cell account-api-keys-table-cell-name">
                {renaming ? (
                  <form
                    className="account-logins-inline-form"
                    onSubmit={(event) => {
                      event.preventDefault();
                      onRename(login.id, field(event, 'name'));
                    }}
                  >
                    <input
                      name="name"
                      aria-label={t('newName')}
                      defaultValue={login.name}
                      maxLength={MAX_LOGIN_NAME}
                      required
                      className="account-api-keys-create-form-input"
                    />
                    <button type="submit" disabled={busy} className="account-api-keys-confirm-yes">
                      {tCommon('save')}
                    </button>
                    <button
                      type="button"
                      onClick={() => onEdit(null)}
                      className="account-api-keys-create-form-cancel"
                    >
                      {tCommon('cancel')}
                    </button>
                  </form>
                ) : (
                  login.name
                )}
                <span className="account-logins-kind">{login.kind_label}</span>
              </td>
              <td className="account-api-keys-table-cell">
                <span className={`account-logins-state account-logins-state-${login.state}`}>
                  {loginStateText(login, now)}
                </span>
              </td>
              <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
                <LoginUsage login={login} now={now} />
              </td>
              <td className="account-api-keys-table-cell account-api-keys-table-cell-actions">
                {confirmingId === login.id ? (
                  <span className="account-api-keys-confirm">
                    {t('removeConfirm')}
                    <button
                      type="button"
                      onClick={() => onRemove(login.id)}
                      disabled={busy}
                      className="account-api-keys-confirm-yes"
                    >
                      {busy ? t('removing') : tCommon('remove')}
                    </button>
                    <button
                      type="button"
                      onClick={onCancelRemove}
                      disabled={busy}
                      className="account-api-keys-create-form-cancel"
                    >
                      {t('keep')}
                    </button>
                  </span>
                ) : replacing ? (
                  <form
                    className="account-logins-inline-form"
                    autoComplete="off"
                    onSubmit={(event) => {
                      event.preventDefault();
                      const form = event.currentTarget;
                      onReplace(login.id, field(event, 'token'));
                      form.reset(); // the token leaves the page at once
                    }}
                  >
                    <input
                      name="token"
                      type="password"
                      autoComplete="off"
                      aria-label={t('newToken')}
                      placeholder={t('newToken')}
                      maxLength={MAX_TOKEN + 2}
                      required
                      className="account-api-keys-create-form-input"
                    />
                    <button type="submit" disabled={busy} className="account-api-keys-confirm-yes">
                      {busy ? t('checking') : t('replace')}
                    </button>
                    <button
                      type="button"
                      onClick={() => onEdit(null)}
                      className="account-api-keys-create-form-cancel"
                    >
                      {tCommon('cancel')}
                    </button>
                  </form>
                ) : (
                  <span className="account-logins-actions">
                    <button
                      type="button"
                      onClick={() => onRefresh(login.id)}
                      disabled={busy || !login.usage_available}
                      className="account-api-keys-icon-button"
                      aria-label={t('readUsage', { name: login.name })}
                    >
                      <RefreshCw size={16} />
                    </button>
                    <button
                      type="button"
                      onClick={() => onEdit({ id: login.id, what: 'rename' })}
                      className="account-api-keys-icon-button"
                      aria-label={t('rename', { name: login.name })}
                    >
                      <Pencil size={16} />
                    </button>
                    <button
                      type="button"
                      onClick={() => onEdit({ id: login.id, what: 'replace' })}
                      className="account-api-keys-create-form-cancel"
                    >
                      {t('replaceToken')}
                    </button>
                    <button
                      type="button"
                      onClick={() => onAskRemove(login.id)}
                      className="account-api-keys-icon-button account-api-keys-icon-button-delete"
                      aria-label={t('remove', { name: login.name })}
                    >
                      <Trash2 size={16} />
                    </button>
                  </span>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

type OrderPanelProps = {
  entries: string[];
  logins: Login[];
  busy: boolean;
  onMove: (index: number, by: -1 | 1) => void;
  onOrganisation: (on: boolean) => void;
};

/** The order in which sessions use the logins of one kind, and the organisation's key. */
export function OrderPanel({ entries, logins, busy, onMove, onOrganisation }: OrderPanelProps) {
  const t = useTranslations('account.logins');
  const names = new Map(logins.map((login) => [login.id, login.name]));
  const withOrganisation = entries.includes(ORGANISATION);
  return (
    <section className="account-logins-order" aria-label={t('order.title')}>
      <h3 className="account-api-keys-usage-title">{t('order.title')}</h3>
      <p className="account-api-keys-usage-description">
        {t('order.hint')}
      </p>
      <ol className="account-logins-order-list">
        {entries.map((entry, index) => {
          const name = entry === ORGANISATION ? t('order.organisationKey') : (names.get(entry) ?? entry);
          return (
            <li key={entry} className="account-logins-order-item">
              <span>{name}</span>
              <button
                type="button"
                onClick={() => onMove(index, -1)}
                disabled={busy || index === 0}
                className="account-api-keys-icon-button"
                aria-label={t('order.up', { name })}
              >
                <ArrowUp size={14} />
              </button>
              <button
                type="button"
                onClick={() => onMove(index, 1)}
                disabled={busy || index === entries.length - 1}
                className="account-api-keys-icon-button"
                aria-label={t('order.down', { name })}
              >
                <ArrowDown size={14} />
              </button>
            </li>
          );
        })}
      </ol>
      <button
        type="button"
        onClick={() => onOrganisation(!withOrganisation)}
        disabled={busy}
        className="account-api-keys-create-form-cancel"
      >
        {withOrganisation ? t('order.removeOrganisationKey') : t('order.addOrganisationKey')}
      </button>
    </section>
  );
}

type AddLoginFormProps = {
  acknowledgement: Acknowledgement;
  busy: boolean;
  onAdd: (name: string, token: string) => void;
  onCancel: () => void;
};

/** The add form: the instruction, a name, the token (never kept), the text to confirm. */
export function AddLoginForm({ acknowledgement, busy, onAdd, onCancel }: AddLoginFormProps) {
  const t = useTranslations('account.logins');
  const tCommon = useTranslations('common');
  return (
    <form
      className="account-api-keys-secret account-logins-add"
      aria-label={t('form.title')}
      autoComplete="off"
      onSubmit={(event) => {
        event.preventDefault();
        const form = event.currentTarget;
        onAdd(field(event, 'name'), field(event, 'token'));
        form.reset(); // the token leaves the page at once
      }}
    >
      <h3 className="account-api-keys-secret-title">{t('form.subscription')}</h3>
      <p className="account-api-keys-usage-description">{translate(SETUP_INSTRUCTION)}</p>
      <p className="account-api-keys-usage-description">{t('nextAgents')}</p>
      <label className="account-logins-label">
        {tCommon('name')}
        <input
          name="name"
          maxLength={MAX_LOGIN_NAME}
          required
          placeholder={t('form.namePlaceholder')}
          className="account-api-keys-create-form-input"
        />
      </label>
      <label className="account-logins-label">
        {t('form.token')}
        <input
          name="token"
          type="password"
          autoComplete="off"
          spellCheck={false}
          maxLength={MAX_TOKEN + 2}
          required
          className="account-api-keys-create-form-input"
        />
      </label>
      <p className="account-logins-ack-text">{acknowledgement.text}</p>
      <label className="account-logins-ack">
        <input name="acknowledged" type="checkbox" required />{t('form.acknowledge')}
      </label>
      <span className="account-logins-actions">
        <button type="submit" disabled={busy} className="account-api-keys-confirm-yes">
          {busy ? t('form.checking') : tCommon('add')}
        </button>
        <button type="button" onClick={onCancel} className="account-api-keys-create-form-cancel">
          {tCommon('cancel')}
        </button>
      </span>
    </form>
  );
}
