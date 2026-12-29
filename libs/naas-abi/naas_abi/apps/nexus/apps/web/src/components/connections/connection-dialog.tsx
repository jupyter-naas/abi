'use client';

/**
 * What Excel and Power BI ask for to read a table: its address, the person's user name and the
 * password, shown once. Opened from a table's Export menu (`ConnectTableDialog`, which connects it)
 * and from Account › Connections after a new password.
 */
import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { CopyButton } from '@/components/ui/copy-button';
import { Dialog } from '@/components/ui/dialog';
import { Ltr } from '@/components/ui/ltr';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import {
  connectTable,
  connectionsErrorText,
  regeneratePassword,
  type ConnectedTable,
  type ConnectionMade,
} from '@/lib/connections';

function Value({ label, value }: { label: string; value: string }) {
  const t = useTranslations('connections.dialog');
  return (
    <div className="flex items-center gap-3 border-b border-border py-2 last:border-b-0" data-value={label}>
      <dt className="w-28 shrink-0 text-muted-foreground max-md:w-24">{label}</dt>
      <dd className="m-0 min-w-0 flex-1 break-all font-mono text-xs text-foreground">
        <Ltr>{value}</Ltr>
      </dd>
      <CopyButton value={value} label={t('copy', { what: label })} />
    </div>
  );
}

const strong = { b: (chunks: React.ReactNode) => <strong className="font-medium text-foreground">{chunks}</strong> };

export function ConnectionDialog({
  table,
  made,
  error = null,
  busy = false,
  onRegenerate,
  onClose,
  manageLink = false,
}: {
  table: string;
  /** Null while the connection is made. */
  made: ConnectionMade | null;
  error?: Text | null;
  busy?: boolean;
  onRegenerate?: () => void;
  onClose: () => void;
  /** A link to Account › Connections, where the page is another. */
  manageLink?: boolean;
}) {
  const t = useTranslations('connections.dialog');
  const tc = useTranslations('common');
  const text = useText();
  return (
    <Dialog
      size="lg"
      title={t.rich('title', { name: table, table: (chunks) => <em>{chunks}</em> })}
      aria-label={t('titleText', { name: table })}
      onClose={onClose}
      data-connection-dialog
      footer={
        <>
          {manageLink ? (
            <Link href="/account/connections" className="text-sm text-muted-foreground hover:text-foreground">
              {t('manage')}
            </Link>
          ) : null}
          <Button onClick={onClose}>{tc('done')}</Button>
        </>
      }
    >
      {error ? <Notice tone="error">{text(error)}</Notice> : null}
      {made ? (
        <>
          <dl className="m-0 border border-border px-3">
            <Value label={t('address')} value={made.connection.address} />
            <Value label={t('username')} value={made.connection.username} />
            {made.password ? <Value label={t('password')} value={made.password} /> : null}
          </dl>
          {made.password ? (
            <p className="m-0 text-xs text-muted-foreground">{t('once')}</p>
          ) : (
            <div className="space-y-2">
              <p className="m-0 text-muted-foreground">{t('already')}</p>
              <Button variant="secondary" size="sm" disabled={busy} onClick={onRegenerate} data-action="regenerate">
                {busy ? t('generating') : t('generate')}
              </Button>
            </div>
          )}
          <div className="space-y-1.5 bg-muted/50 px-3 py-3 text-muted-foreground">
            <p className="m-0">{t.rich('excel', strong)}</p>
            <p className="m-0">{t.rich('powerBi', strong)}</p>
            <p className="m-0">{t.rich('signIn', strong)}</p>
          </div>
          <p className="m-0 text-muted-foreground">{t('whole')}</p>
        </>
      ) : error ? null : (
        <Loading label={t('preparing')} />
      )}
    </Dialog>
  );
}

/** Connects the table when it opens. */
export function ConnectTableDialog({ table, onClose }: { table: ConnectedTable; onClose: () => void }) {
  const [made, setMade] = useState<ConnectionMade | null>(null);
  const [error, setError] = useState<Text | null>(null);
  const [busy, setBusy] = useState(false);
  // Once: React runs an effect twice in development, and the second answer has no password.
  const asked = useRef(false);

  useEffect(() => {
    if (asked.current) return;
    asked.current = true;
    connectTable(table)
      .then(setMade)
      .catch((failure) => setError(connectionsErrorText(failure, msg('connections.errors.connect'))));
  }, [table]);

  const regenerate = async () => {
    if (!made) return;
    setBusy(true);
    setError(null);
    try {
      setMade(await regeneratePassword(made.connection.id));
    } catch (failure) {
      setError(connectionsErrorText(failure, msg('connections.errors.regenerate')));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ConnectionDialog
      table={table.table}
      made={made}
      error={error}
      busy={busy}
      onRegenerate={() => void regenerate()}
      onClose={onClose}
      manageLink
    />
  );
}
