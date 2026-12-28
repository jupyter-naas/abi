'use client';

import { useState } from 'react';
import { Info } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { useDismiss } from '@/hooks/use-dismiss';

/** The disclaimer under the composer (`chat.composerDisclaimer.text`). */
export function ComposerDisclaimer() {
  const t = useTranslations('chat.composerDisclaimer');
  return <>{t('text')}</>;
}

/**
 * The disclaimer on a small screen: an "i" in the composer toolbar that shows
 * the sentence on tap, instead of a line under the composer. CSS shows one or
 * the other (`.chat-composer-disclaimer*` in chat-agent-selector.css).
 */
export function ComposerDisclaimerInfo() {
  const t = useTranslations('chat.composerDisclaimer');
  const [open, setOpen] = useState(false);
  const { ref, triggerRef } = useDismiss(open, setOpen);
  return (
    <div className="chat-composer-disclaimer-info relative shrink-0" ref={ref}>
      <button
        ref={triggerRef}
        type="button"
        className={cn('chat-composer-action', open && 'is-active')}
        aria-label={t('about')}
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <Info size={16} />
      </button>
      {open && (
        <p className="chat-context-usage-popover is-end chat-composer-disclaimer-popover" role="status">
          {t('text')}
        </p>
      )}
    </div>
  );
}
