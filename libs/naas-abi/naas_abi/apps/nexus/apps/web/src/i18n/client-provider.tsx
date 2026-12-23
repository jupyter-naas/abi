'use client';

import { useMemo, type ReactNode } from 'react';
import { DirectionProvider } from '@radix-ui/react-direction';
import { NextIntlClientProvider, useLocale, useMessages, type AbstractIntlMessages } from 'next-intl';
import type { Language, RenderLocale } from './config';
import { localeDirection } from './direction';
import { LanguagesProvider } from './languages';
import { registerMessages } from './registry';

/** The browser's time zone (dates show in it); the server renders in its own. */
const BROWSER_TIME_ZONE =
  typeof window !== 'undefined' ? Intl.DateTimeFormat().resolvedOptions().timeZone : undefined;

/**
 * The root provider: the locale of the request, the namespaces every page needs
 * (`ROOT_NAMESPACES`) and the languages to choose from, rendered by the root layout. It gives Radix
 * the page's direction (#2241), so menus, tabs and arrow keys follow it.
 */
export function IntlRootProvider({
  locale,
  messages,
  languages,
  children,
}: {
  locale: RenderLocale;
  messages: AbstractIntlMessages;
  languages: readonly Language[];
  children: ReactNode;
}) {
  registerMessages(locale, messages);
  return (
    <NextIntlClientProvider locale={locale} messages={messages} timeZone={BROWSER_TIME_ZONE}>
      <DirectionProvider dir={localeDirection(locale)}>
        <LanguagesProvider languages={languages}>{children}</LanguagesProvider>
      </DirectionProvider>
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
