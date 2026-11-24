'use client';

import { useEffect, useMemo, useState } from 'react';
import { Mail } from 'lucide-react';
import {
  createReceivedInvitationsApi,
  invitationText,
  type ReceivedInvitation,
  type ReceivedInvitationsApi,
} from '@/lib/received-invitations';
import { useAuthStore } from '@/stores/auth';
import './received-invitations.css';

function reloadPage(): void {
  window.location.reload();
}

/**
 * The invitations waiting for the signed-in person's consent (#905), on every page (it is in the
 * root layout): an admin of an organization they do not belong to asked them to join it. Each
 * says who asks, where and at which level in that organization. Accept joins (checked again as
 * the inviting person), then the page reloads to show where; Decline gives nothing. Shows nothing
 * when there is none.
 */
export function ReceivedInvitations({
  api,
  onAccepted = reloadPage,
}: {
  api?: ReceivedInvitationsApi;
  onAccepted?: () => void;
}) {
  const signedIn = useAuthStore((s) => s.isAuthenticated);
  const client = useMemo(() => api ?? createReceivedInvitationsApi(), [api]);
  const [items, setItems] = useState<ReceivedInvitation[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!signedIn) {
      setItems([]);
      return;
    }
    let live = true;
    void client
      .list()
      .then((found) => {
        if (live) setItems(found);
      })
      .catch(() => {
        // Not shown: the banner only offers what it could read.
      });
    return () => {
      live = false;
    };
  }, [signedIn, client]);

  if (!items.length) return null;

  const answer = async (invitation: ReceivedInvitation, accept: boolean) => {
    setBusy(invitation.id);
    setError(null);
    try {
      if (accept) await client.accept(invitation.id);
      else await client.decline(invitation.id);
      setItems((all) => all.filter((i) => i.id !== invitation.id));
      if (accept) onAccepted();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="received-invitations" role="region" aria-label="Invitations">
      {items.map((invitation) => (
        <div key={invitation.id} className="received-invitation" data-received-invitation={invitation.id}>
          <Mail size={14} aria-hidden="true" />
          <p className="received-invitation-text">{invitationText(invitation)}</p>
          <button
            type="button"
            className="received-invitation-accept"
            disabled={busy !== null}
            onClick={() => void answer(invitation, true)}
          >
            Accept
          </button>
          <button
            type="button"
            className="received-invitation-decline"
            disabled={busy !== null}
            onClick={() => void answer(invitation, false)}
          >
            Decline
          </button>
        </div>
      ))}
      {error && (
        <p className="received-invitation-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
