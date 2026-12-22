'use client';

import { useCallback, useEffect, useState } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { AlertCircle, Mail, RefreshCw, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { useConfirm } from '@/components/ui/dialogs';
import { settingsTable } from '@/components/settings/settings-ui';
import { msg, useText, type Text } from '@/i18n/message';
import { parseDate } from '@/i18n/format';
import {
  failureText,
  fetchInvitations,
  invitationRoles,
  resendInvitation,
  revokeInvitation,
  type Invitation,
  type InviteScope,
} from '@/lib/invitations';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';

/**
 * The invitations still waiting for their person to sign in, with resend and
 * revoke. Reloads when `refreshKey` changes (after an invite). Renders nothing
 * while there is none, so a deployment without identity providers never sees it.
 */
export function PendingInvitations({
  scope,
  id,
  canManage,
  refreshKey = 0,
}: {
  scope: InviteScope;
  id: string;
  canManage: boolean;
  refreshKey?: number;
}) {
  const t = useTranslations('invitations.pending');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [error, setError] = useState<Text>('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const { confirm, dialog } = useConfirm();

  const load = useCallback(async () => {
    try {
      setInvitations(await fetchInvitations(scope, id));
      setError('');
    } catch (failure) {
      setInvitations([]);
      setError(failureText(failure, msg('invitations.api.loadFailed')));
    }
  }, [scope, id]);

  useEffect(() => {
    if (canManage && id) void load();
  }, [canManage, id, load, refreshKey]);

  if (!canManage || (invitations.length === 0 && !error)) return null;

  const resend = async (invitation: Invitation) => {
    setBusy(invitation.id);
    setNotice('');
    setError('');
    try {
      const sent = await resendInvitation(invitation.id);
      setNotice(
        sent.sign_in_email_sent
          ? t('emailedAgain', { email: invitation.email })
          : t('notSent', { email: invitation.email })
      );
    } catch (failure) {
      setError(failureText(failure, msg('invitations.api.resendFailed')));
    } finally {
      setBusy(null);
    }
  };

  const revoke = async (invitation: Invitation) => {
    if (
      !(await confirm({
        title: t('revokeConfirm', { email: invitation.email }),
        confirmLabel: tc('revoke'),
      }))
    ) {
      return;
    }
    setBusy(invitation.id);
    setNotice('');
    setError('');
    try {
      await revokeInvitation(invitation.id);
      await load();
    } catch (failure) {
      setError(failureText(failure, msg('invitations.api.revokeFailed')));
    } finally {
      setBusy(null);
    }
  };

  return (
    <Card
      title={t('title')}
      description={t('description')}
    >
      {error && (
        <Notice tone="error" icon={<AlertCircle size={14} />} className="mb-4">
          {text(error)}
        </Notice>
      )}
      {notice && (
        <Notice tone="info" icon={<Mail size={14} />} className="mb-4">
          {notice}
        </Notice>
      )}
      <div className={settingsTable.wrapper}>
        <table className={settingsTable.table}>
          <thead>
            <tr className={settingsTable.headRow}>
              <th className={settingsTable.th}>{tc('email')}</th>
              <th className={settingsTable.th}>{tc('role')}</th>
              <th className={settingsTable.th}>{t('provider')}</th>
              <th className={settingsTable.th}>{t('invited')}</th>
              <th className={`${settingsTable.th} text-right`}>{tc('actions')}</th>
            </tr>
          </thead>
          <tbody>
            {invitations.map((invitation) => (
              <tr key={invitation.id} className={settingsTable.row}>
                <td className={settingsTable.td}>{invitation.email}</td>
                <td className={settingsTable.td}>{invitationRoles(invitation).map(text).join(' · ') || '—'}</td>
                <td className={settingsTable.td}>{invitation.provider}</td>
                <td className={`${settingsTable.td} text-muted-foreground`}>
                  {invitation.created_at
                    ? format.dateTime(parseDate(invitation.created_at) ?? new Date(invitation.created_at), { dateStyle: 'short' })
                    : '—'}
                </td>
                <td className={`${settingsTable.td} text-right`}>
                  <div className="flex justify-end gap-1">
                    <Button
                      variant="secondary"
                      size="icon"
                      title={t('resendTitle')}
                      disabled={busy === invitation.id}
                      onClick={() => void resend(invitation)}
                    >
                      <RefreshCw size={14} />
                    </Button>
                    <Button
                      variant="destructive-ghost"
                      size="icon"
                      title={t('revokeTitle')}
                      disabled={busy === invitation.id}
                      onClick={() => void revoke(invitation)}
                    >
                      <X size={14} />
                    </Button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {dialog}
    </Card>
  );
}
