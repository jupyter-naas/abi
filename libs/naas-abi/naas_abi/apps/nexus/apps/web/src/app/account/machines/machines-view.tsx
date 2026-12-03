import { Check, Copy, Laptop, Trash2 } from 'lucide-react';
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
  left: string | null;
  copied: boolean;
  onCopy: () => void;
  onDismiss: () => void;
};

/** The code just made, shown once, with the commands to run on the machine. */
export function CodePanel({ code, left, copied, onCopy, onDismiss }: CodePanelProps) {
  const commands = enrolCommands(code.code, code.api_url);
  return (
    <section className="account-api-keys-secret" aria-label="Enrol code">
      <h3 className="account-api-keys-secret-title">Enrol your machine</h3>
      <p role="alert" className="account-api-keys-secret-warning">
        {left
          ? `This code works once, for ${left} more. It is not stored: if you lose it, make another.`
          : 'This code expired: make another.'}
      </p>
      <div className="account-api-keys-key-row">
        <code className="account-api-keys-secret-code account-machines-code">{code.code}</code>
        <button
          type="button"
          onClick={onCopy}
          className="account-api-keys-icon-button"
          aria-label="Copy the commands"
        >
          {copied ? (
            <Check size={14} className="account-api-keys-icon-button-copied" />
          ) : (
            <Copy size={14} />
          )}
        </button>
      </div>
      <p className="account-api-keys-usage-description">On the machine, run:</p>
      <pre className="account-api-keys-usage-code">{commands.join('\n')}</pre>
      <p className="account-api-keys-usage-description">
        The machine shows in the list below when it is enrolled.
      </p>
      <button type="button" onClick={onDismiss} className="account-api-keys-create-form-cancel">
        Done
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
  if (machines.length === 0) {
    return (
      <div className="account-api-keys-empty">
        <Laptop size={32} className="account-api-keys-empty-icon" />
        <p className="account-api-keys-empty-text">No machines enrolled yet</p>
      </div>
    );
  }
  return (
    <table className="account-api-keys-table">
      <thead>
        <tr className="account-api-keys-table-head-row">
          <th className="account-api-keys-table-head-cell">Name</th>
          <th className="account-api-keys-table-head-cell">OS</th>
          <th className="account-api-keys-table-head-cell">Status</th>
          <th className="account-api-keys-table-head-cell">Last seen</th>
          <th className="account-api-keys-table-head-cell">Node version</th>
          <th className="account-api-keys-table-head-cell">Direct</th>
          <th className="account-api-keys-table-head-cell account-api-keys-table-head-cell-actions">
            Actions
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
                {machine.online ? 'Online' : 'Offline'}
              </span>
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
              {formatLastSeen(machine.last_seen_at, now)}
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
              {machine.node_version || '—'}
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
              {machine.direct_allowed ? 'Allowed' : 'No'}
            </td>
            <td className="account-api-keys-table-cell account-api-keys-table-cell-actions">
              {confirmingId === machine.id ? (
                <span className="account-api-keys-confirm">
                  Remove this machine? Its key stops working at once.
                  <button
                    type="button"
                    onClick={() => onRemove(machine.id)}
                    disabled={removingId === machine.id}
                    className="account-api-keys-confirm-yes"
                  >
                    {removingId === machine.id ? 'Removing…' : 'Remove'}
                  </button>
                  <button
                    type="button"
                    onClick={onCancelRemove}
                    disabled={removingId === machine.id}
                    className="account-api-keys-create-form-cancel"
                  >
                    Keep
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  onClick={() => onAskRemove(machine.id)}
                  className="account-api-keys-icon-button account-api-keys-icon-button-delete"
                  aria-label={`Remove machine ${machine.name}`}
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
