'use client';

import { useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText } from '@/i18n/message';
import { failureText } from '@/lib/invitations';
import { Badge } from '@/components/ui/badge';
import { cn } from '@/lib/utils';
import { resentMessage, statusBadge, type MemberStatus } from '@/lib/people';

/** "Invited" beside someone created who has not signed in yet; nothing for anyone else. */
export function InvitedBadge({ status, className }: { status: MemberStatus | undefined; className?: string }) {
  const text = useText();
  const badge = statusBadge(status);
  if (!badge) return null;
  return (
    <Badge variant="primary" title={text(badge.title)} className={cn('font-normal', className)} data-status="invited">
      {text(badge.label)}
    </Badge>
  );
}

/**
 * Resend: emails an invited person their sign-in link again. Says what happened through
 * `onDone` (the message for the page's notice) or `onError`.
 */
export function ResendButton({
  email,
  resend,
  onDone,
  onError,
  className,
}: {
  email: string;
  /** True when the email was sent. */
  resend: () => Promise<boolean>;
  onDone: (message: string) => void;
  onError: (message: string) => void;
  className?: string;
}) {
  const t = useTranslations('people.memberStatus');
  const text = useText();
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      disabled={busy}
      data-action="resend"
      title={t('resendTitle', { email })}
      aria-label={t('resendAria', { email })}
      className={cn(
        'inline-flex items-center gap-1 px-1.5 py-0.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-50',
        className
      )}
      onClick={async () => {
        setBusy(true);
        try {
          onDone(text(resentMessage(email, await resend())));
        } catch (error) {
          onError(text(failureText(error, msg('people.api.resendFailed'))));
        } finally {
          setBusy(false);
        }
      }}
    >
      <RefreshCw size={12} className={busy ? 'animate-spin' : undefined} />
      {busy ? t('sending') : t('resend')}
    </button>
  );
}
