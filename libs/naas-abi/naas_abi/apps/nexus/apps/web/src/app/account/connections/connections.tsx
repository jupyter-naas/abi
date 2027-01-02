'use client';

/**
 * Account › Connections: the tables the person reads from Excel and Power BI, when each was last
 * read, a new password, delete. A table is connected from its own page (Export). Drawn as the API
 * keys beside it (`api-keys.css`).
 */
import { useCallback, useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Cable, RefreshCw, Trash2 } from 'lucide-react';
import { ConnectionDialog } from '@/components/connections/connection-dialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { Ltr } from '@/components/ui/ltr';
import { LoadError } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { isoDateTime } from '@/i18n/format';
import { useText, type Text } from '@/i18n/message';
import {
  deleteConnection,
  listConnections,
  regeneratePassword,
  type Connection,
  type ConnectionMade,
  type ConnectionsError,
} from '@/lib/connections';
import { useWorkspaceStore } from '@/stores/workspace';
import { AccountPageHeader } from '../components/account-page-header';
import { AccountSectionCard } from '../components/account-section-card';
import '../api-keys/api-keys.css';
import './connections.css';

/** When, to the minute, or `none`. Where it lacks room, it breaks between the date and the time. */
function When({ at, none }: { at: string | null; none: string }) {
  const [day, time] = isoDateTime(at).split(' ');
  if (!time) return <>{none}</>;
  return (
    <Ltr className="account-connections-when">
      <span>{day}</span> <span>{time}</span>
    </Ltr>
  );
}

const nameOf = (connection: Connection) => `${connection.namespace} › ${connection.table}`;

type Asked = { what: 'regenerate' | 'delete'; connection: Connection };

export default function ConnectionsPage() {
  const t = useTranslations('connections');
  const tc = useTranslations('common');
  const text = useText();
  const workspaces = useWorkspaceStore((s) => s.workspaces);
  const [connections, setConnections] = useState<Connection[] | null>(null);
  const [loadError, setLoadError] = useState<Text | null>(null);
  const [asked, setAsked] = useState<Asked | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  // The password just made: in memory until the dialog closes, never in storage.
  const [made, setMade] = useState<ConnectionMade | null>(null);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setConnections(await listConnections());
    } catch (failure) {
      setLoadError((failure as ConnectionsError).text);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const ask = (what: Asked['what'], connection: Connection) => {
    setError(null);
    setAsked({ what, connection });
  };

  const confirm = async () => {
    if (!asked) return;
    const { what, connection } = asked;
    setBusy(true);
    setError(null);
    try {
      if (what === 'delete') {
        await deleteConnection(connection.id);
        setConnections((current) => (current ?? []).filter((c) => c.id !== connection.id));
      } else {
        const result = await regeneratePassword(connection.id);
        setConnections((current) => (current ?? []).map((c) => (c.id === connection.id ? result.connection : c)));
        setMade(result);
      }
      setAsked(null);
    } catch (failure) {
      setError((failure as ConnectionsError).text);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="account-api-keys-page">
      <AccountPageHeader title={t('title')} subtitle={t('subtitle')} />

      {loadError ? (
        <LoadError onRetry={() => void load()}>{text(loadError)}</LoadError>
      ) : connections === null ? (
        <Loading label={t('loading')} />
      ) : connections.length === 0 ? (
        <EmptyState framed icon={<Cable size={20} />} title={t('empty')} description={t('emptyHint')} />
      ) : (
        <AccountSectionCard flush overflowHidden>
          <table className="account-api-keys-table">
            <thead>
              <tr className="account-api-keys-table-head-row">
                <th className="account-api-keys-table-head-cell">{t('columns.table')}</th>
                <th className="account-api-keys-table-head-cell account-connections-wide">{t('columns.created')}</th>
                <th className="account-api-keys-table-head-cell account-connections-wide">{t('columns.expires')}</th>
                <th className="account-api-keys-table-head-cell">{t('columns.lastRead')}</th>
                <th className="account-api-keys-table-head-cell account-api-keys-table-head-cell-actions">
                  {tc('actions')}
                </th>
              </tr>
            </thead>
            <tbody>
              {connections.map((connection) => {
                const name = nameOf(connection); // One connection per table: the row outlives its password's id.
                const expires = connection.expired ? (
                  <Badge>{t('expired')}</Badge>
                ) : (
                  <When at={connection.expires_at} none="—" />
                );
                const workspace = workspaces.find((w) => w.id === connection.workspace_id)?.name;
                return (
                  <tr key={`${connection.workspace_id} ${name}`} className="account-api-keys-table-row" data-connection={connection.id}>
                    <td className="account-api-keys-table-cell account-api-keys-table-cell-name account-connections-name">
                      <Ltr>{name}</Ltr>
                      {workspace ? <div className="account-connections-note">{workspace}</div> : null}
                      <div className="account-connections-note account-connections-phone">
                        {t('columns.expires')} · {expires}
                      </div>
                    </td>
                    <td className="account-api-keys-table-cell account-api-keys-table-cell-meta account-connections-wide">
                      <When at={connection.created_at} none="—" />
                    </td>
                    <td className="account-api-keys-table-cell account-api-keys-table-cell-meta account-connections-wide">
                      {expires}
                    </td>
                    <td className="account-api-keys-table-cell account-api-keys-table-cell-meta">
                      <When at={connection.last_read_at} none={tc('never')} />
                    </td>
                    <td className="account-api-keys-table-cell account-api-keys-table-cell-actions">
                      <span className="account-connections-actions">
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label={t('regenerateLabel', { table: name })}
                          data-action="regenerate"
                          onClick={() => ask('regenerate', connection)}
                        >
                          <RefreshCw size={14} aria-hidden="true" /> <span className="account-connections-wide">{t('regenerate')}</span>
                        </Button>
                        <Button
                          variant="destructive-ghost"
                          size="icon"
                          aria-label={t('deleteLabel', { table: name })}
                          title={tc('delete')}
                          data-action="delete"
                          onClick={() => ask('delete', connection)}
                        >
                          <Trash2 size={16} aria-hidden="true" />
                        </Button>
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </AccountSectionCard>
      )}

      {asked ? (
        <ConfirmDialog
          open
          title={t(`confirm.${asked.what}Title`)}
          description={t(`confirm.${asked.what}`, { table: nameOf(asked.connection) })}
          confirmLabel={asked.what === 'delete' ? tc('delete') : t('confirm.regenerateAction')}
          destructive={asked.what === 'delete'}
          busy={busy}
          error={error ? text(error) : undefined}
          onConfirm={() => void confirm()}
          onCancel={() => setAsked(null)}
        />
      ) : null}
      {made ? <ConnectionDialog table={made.connection.table} made={made} onClose={() => setMade(null)} /> : null}
    </div>
  );
}
