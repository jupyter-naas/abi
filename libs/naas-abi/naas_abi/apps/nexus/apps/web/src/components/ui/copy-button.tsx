'use client';

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Check, Copy } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

/** An icon button that copies ``value``; a check confirms it for a moment. */
export function CopyButton({
  value,
  label,
  className,
}: {
  value: string;
  label?: string;
  /** `hover-reveal` when the row shows it only on hover. */
  className?: string;
}) {
  const t = useTranslations('common');
  const [done, setDone] = useState(false);
  const name = done ? t('copied') : (label ?? t('copy'));
  useEffect(() => {
    if (!done) return;
    const timer = window.setTimeout(() => setDone(false), 1400);
    return () => window.clearTimeout(timer);
  }, [done]);
  return (
    <Button
      variant="ghost"
      size="icon"
      className={cn('copy-button h-7 w-7', className)}
      aria-label={name}
      title={name}
      onClick={(event) => {
        event.stopPropagation();
        void navigator.clipboard?.writeText(value).then(() => setDone(true));
      }}
    >
      {done ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
    </Button>
  );
}
