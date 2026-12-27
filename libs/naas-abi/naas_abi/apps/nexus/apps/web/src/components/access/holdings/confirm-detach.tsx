'use client';

import { useTranslations } from 'next-intl';

/**
 * Detach, asked first: the one control every access table uses (a person's page, a group's,
 * where a policy is attached). ``confirming`` is whether this row asks now; the table keeps
 * which row that is, so one asks at a time.
 */
export function ConfirmDetach({
  label,
  confirming,
  onAsk,
  onKeep,
  onConfirm,
  verb = 'detach',
}: {
  /** What the Detach button says to assistive technology: what, from whom, where. */
  label: string;
  confirming: boolean;
  onAsk: () => void;
  onKeep: () => void;
  onConfirm: () => void;
  /** The action said on the button: Detach, or Remove (a member from a group). */
  verb?: 'detach' | 'remove';
}) {
  const t = useTranslations('access.holdings');
  if (!confirming) {
    return (
      <button type="button" className="access-button" aria-label={label} onClick={onAsk}>
        {t('verb', { verb })}
      </button>
    );
  }
  return (
    <span className="access-holding-confirm">
      <button type="button" className="access-button access-holding-danger" onClick={onConfirm}>
        {t('confirmVerb', { verb })}
      </button>
      <button type="button" className="access-button" onClick={onKeep}>
        {t('keep')}
      </button>
    </span>
  );
}
