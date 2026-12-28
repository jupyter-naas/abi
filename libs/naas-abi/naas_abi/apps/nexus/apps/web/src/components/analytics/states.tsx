'use client';

import type { ReactNode } from 'react';
import { AlertTriangle, Loader2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useText, type Text } from '@/i18n/message';

/** A read under way: "Loading…", or what is loaded ("Loading usage…"). */
export function LoadingBlock({ label }: { label?: string }) {
  const tc = useTranslations('common');
  return (
    <div className="flex items-center justify-center gap-2 py-20 text-sm text-muted-foreground">
      <Loader2 size={16} className="animate-spin" />
      {label ?? tc('loading')}
    </div>
  );
}

export function ErrorBlock({ message }: { message: Text }) {
  const text = useText();
  return (
    <div className="flex items-center justify-center gap-2 border border-destructive/30 bg-destructive/5 p-6 text-sm text-destructive">
      <AlertTriangle size={16} />
      {text(message)}
    </div>
  );
}

export function EmptyBlock({ children }: { children: ReactNode }) {
  return (
    <div className="py-16 text-center">
      <p className="text-sm text-muted-foreground">{children}</p>
    </div>
  );
}
