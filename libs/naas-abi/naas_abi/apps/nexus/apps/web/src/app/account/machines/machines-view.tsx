import { Check, Copy, Laptop, Trash2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import {
  EnrolCode,
  Machine,
  enrolCommands,
  formatLastSeen,
  formatPlatform,
} from '@/lib/machines';

type CodePanelProps = {
  code: EnrolCode;
  /** "m:ss" left, or null once the code expired. */
  timeLeft: string | null;
  copied: boolean;
  onCopy: () => void;
  onDismiss: () => void;
};

/** The code just made, shown once, with the commands to run on the machine. */
export function CodePanel({ code, timeLeft, copied, onCopy, onDismiss }: CodePanelProps) {
  const t = useTranslations('account.machines');
  const tCommon = useTranslations('common');
  const commands = enrolCommands(code.code, code.api_url);
  return (
    <section className="account-api-keys-secret" aria-label={t('enrol.region')}>
      <h3 className="account-api-keys-secret-title">{t('enrol.title')}</h3>
      <p role="alert" className="account-api-keys-secret-warning">
        {timeLeft
          ? t('enrol.validFor', { time: timeLeft })
          : t('enrol.expired')}
      </p>
      <div className="account-api-keys-key-row">
        <code className="account-api-keys-secret-code account-machines-code">{code.code}</code>
        <button
          type="button"
          onClick={onCopy}
          className="account-api-keys-icon-button"
          aria-label={t('enrol.copy')}
        >
          {copied ? (
            <Check size={14} className="account-api-keys-icon-button-copied" />
          ) : (
            <Copy size={14} />
          )}
        </button>
      </div>
      <p className="account-api-keys-usage-description">{t('enrol.run')}</p>
      <pre className="account-api-keys-usage-code">{commands.join('\n')}</pre>
      <p className="account-api-keys-usage-description">
        {t('enrol.shows')}
      </p>
      <button type="button" onClick={onDismiss} className="account-api-keys-create-form-cancel">
        {tCommon('done')}
      </button>
    </section>
  );
}

type MachinesTableProps = {
  machines: Machine[];
  confirmingId: string | null;
  removingId: string | null;
  onAskRemove: (id: string) => void;
  onCancelRemove: () => void;
  onRemove: (id: string) => void;
  now?: number;
};

export function MachinesTable({
  machines,
  confirmingId,
  removingId,
  onAskRemove,
  onCancelRemove,
  onRemove,
  now,
}: MachinesTableProps) {
  const t = useTranslations('account.machines');
  const tCommon = useTranslations('common');
  if (machines.length === 0) {
    return (
      <div className="account-api-keys-empty">
        <Laptop size={32} className="account-api-keys-empty-icon" />
        <p className="account-api-keys-empty-text">{t('empty')}</p>
      </div>
    );
  }
  return (
    <table className="account-api-keys-table">
      <thead>
        <tr className="account-api-keys-table-head-row">
          <th className="account-api-keys-table-head-cell">{tCommon('name')}</th>
          <th className="account-api-keys-table-head-cell">{t('columns.os')}</th>
          <th className="account-api-keys-table-head-cell">{tCommon('status')}</th>
          <th className="account-api-keys-table-head-cell">{tCommon('lastSeen')}</th>
          <th className="account-api-keys-table-head-cell">{t('columns.nodeVersion')}</th>
          <th className="account-api-keys-table-head-cell">{t('columns.direct')}</th>
          <th className="account-api-keys-table-head-cell account-api-keys-table-head-cell-actions">
            {tCommon('actions')}
          </th>
        </tr>
      </thead>
      <tbody>
        {machines.map((machine) => (
          <tr key={machine.id} className="account-api-keys-table-row">
            <td className="account-api-keys-table-cell account-api-keys-table-cell-name">
              {machine.name}
              <code className="account-api-keys-key-code account-machines-account">
                {machine.account_name}
              </code>
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
              {formatPlatform(machine)}
            </td>
            <td className="account-api-keys-table-cell">
              <span
                className={`account-machines-online account-machines-online-${machine.online ? 'yes' : 'no'}`}
              >
                {machine.online ? t('online') : t('offline')}
              </span>
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
              {formatLastSeen(machine.last_seen_at, now)}
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
              {machine.node_version || '—'}
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
              {machine.direct_allowed ? t('allowed') : tCommon('no')}
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-actions">
              {confirmingId === machine.id ? (
                <span className="account-api-keys-confirm">
                  {t('removeConfirm')}
                  <button
                    type="button"
                    onClick={() => onRemove(machine.id)}
                    disabled={removingId === machine.id}
                    className="account-api-keys-confirm-yes"
                  >
                    {removingId === machine.id ? t('removing') : tCommon('remove')}
                  </button>
                  <button
                    type="button"
                    onClick={onCancelRemove}
                    disabled={removingId === machine.id}
                    className="account-api-keys-create-form-cancel"
                  >
                    {t('keep')}
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  onClick={() => onAskRemove(machine.id)}
                  className="account-api-keys-icon-button account-api-keys-icon-button-delete"
                  aria-label={t('remove', { name: machine.name })}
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
