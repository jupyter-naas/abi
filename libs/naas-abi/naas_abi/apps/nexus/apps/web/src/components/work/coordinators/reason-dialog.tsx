'use client';

/** Asks for an optional reason before an answer that refuses (Decline, Deny). */
import { useId, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Textarea } from '@/components/ui/input';
import { MAX_REASON } from '@/lib/work/coordinators';

export function ReasonDialog({
  title,
  label,
  confirmLabel,
  busy = false,
  onConfirm,
  onCancel,
}: {
  title: string;
  label: string;
  confirmLabel: string;
  busy?: boolean;
  onConfirm: (reason: string) => void;
  onCancel: () => void;
}) {
  const tCommon = useTranslations('common');
  const id = useId();
  const [reason, setReason] = useState('');
  return (
    <Dialog
      title={title}
      onClose={onCancel}
      onSubmit={() => onConfirm(reason.trim())}
      dismissible={!busy}
      footer={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={busy}>
            {tCommon('cancel')}
          </Button>
          <Button variant="destructive" onClick={() => onConfirm(reason.trim())} disabled={busy} data-testid="reason-confirm">
            {confirmLabel}
          </Button>
        </>
      }
    >
      <Field label={label} htmlFor={id}>
        <Textarea id={id} rows={3} value={reason} maxLength={MAX_REASON} onChange={(e) => setReason(e.target.value)} />
      </Field>
    </Dialog>
  );
}
