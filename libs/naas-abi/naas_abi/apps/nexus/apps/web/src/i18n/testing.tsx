import { createElement, type ReactElement, type ReactNode } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { NextIntlClientProvider, createTranslator, type AbstractIntlMessages } from 'next-intl';
import en from '../../messages/en.json';
import fr from '../../messages/fr.json';
import { registerMessages } from './registry';

/**
 * Tests render with a catalog, as the app does: the English one by default, so a test that asserts
 * English keeps doing so. `mount` (`lib/testing/mount.ts`) wraps with it already.
 *
 *   const html = renderWithIntl(createElement(Notice, { tone: 'error' }));
 *   const page = await mount(AppearancePage, {});             // English
 *   const page = await mount(AppearancePage, {}, { locale: 'fr' });
 */
export const TEST_CATALOGS = { en, fr } as const;

export type TestLocale = keyof typeof TEST_CATALOGS;

export interface IntlTestOptions {
  locale?: TestLocale;
  messages?: AbstractIntlMessages;
}

/** The provider tests render under: the whole catalog of the language, in UTC. */
export function IntlTestProvider({ locale = 'en', messages, children }: IntlTestOptions & { children?: ReactNode }) {
  const catalog = messages ?? (TEST_CATALOGS[locale] as AbstractIntlMessages);
  registerMessages(locale, catalog);
  return (
    <NextIntlClientProvider locale={locale} messages={catalog} timeZone="UTC">
      {children}
    </NextIntlClientProvider>
  );
}

/** An element wrapped in the test provider. */
export function withIntl(element: ReactElement, options: IntlTestOptions = {}): ReactElement {
  return createElement(IntlTestProvider, options, element);
}

/** Static markup of an element, rendered with the catalog (English by default). */
export function renderWithIntl(element: ReactElement, options: IntlTestOptions = {}): string {
  return renderToStaticMarkup(withIntl(element, options));
}

/** A translator over a test catalog, to build the text a test expects: `t('common.save')`. */
export function testTranslator(locale: TestLocale = 'en') {
  return createTranslator({ locale, messages: TEST_CATALOGS[locale] as typeof en });
}
