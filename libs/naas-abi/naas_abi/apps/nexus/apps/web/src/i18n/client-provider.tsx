'use client';

import { useMemo, type ReactNode } from 'react';
import { NextIntlClientProvider, useLocale, useMessages, type AbstractIntlMessages } from 'next-intl';
import type { RenderLocale } from './config';
import { registerMessages } from './registry';

/** The browser's time zone (dates show in it); the server renders in its own. */
const BROWSER_TIME_ZONE =
  typeof window !== 'undefined' ? Intl.DateTimeFormat().resolvedOptions().timeZone : undefined;

/**
 * The root provider: the locale of the request and the namespaces every page needs
 * (`ROOT_NAMESPACES`), rendered by the root layout.
 */
export function IntlRootProvider({
  locale,
  messages,
  children,
}: {
  locale: RenderLocale;
  messages: AbstractIntlMessages;
  children: ReactNode;
}) {
  registerMessages(locale, messages);
  return (
    <NextIntlClientProvider locale={locale} messages={messages} timeZone={BROWSER_TIME_ZONE}>
      {children}
    </NextIntlClientProvider>
  );
}

/**
 * A feature's namespaces, added to those of the providers above (`IntlScope` renders it): the
 * page receives what it uses, never the whole catalog.
 */
export function IntlScopeProvider({ messages, children }: { messages: AbstractIntlMessages; children: ReactNode }) {
  const parent = useMessages() as AbstractIntlMessages;
  const locale = useLocale();
  const merged = useMemo(() => ({ ...parent, ...messages }), [parent, messages]);
  registerMessages(locale, messages);
  return (
    <NextIntlClientProvider locale={locale} messages={merged}>
      {children}
    </NextIntlClientProvider>
  );
}
