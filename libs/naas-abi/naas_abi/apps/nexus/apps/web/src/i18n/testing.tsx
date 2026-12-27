import { createElement, type ReactElement, type ReactNode } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { NextIntlClientProvider, createFormatter, createTranslator, type AbstractIntlMessages } from 'next-intl';
import en from '../../messages/en.json';
import fr from '../../messages/fr.json';
import type { Formatter } from './format';
import type { Text } from './message';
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

/**
 * For a test of code outside components whose words come from `translate` (a model of `lib`): the
 * whole catalog of the language, as a page would have received it. The registry is the browser's, so
 * the test file runs in jsdom (`// @vitest-environment jsdom`).
 */
export function registerTestCatalog(locale: TestLocale = 'en'): void {
  registerMessages(locale, TEST_CATALOGS[locale] as AbstractIntlMessages);
}

/** Static markup of an element, rendered with the catalog (English by default). */
export function renderWithIntl(element: ReactElement, options: IntlTestOptions = {}): string {
  return renderToStaticMarkup(withIntl(element, options));
}

/**
 * A translator over a test catalog, to build the text a test expects: `t('common.save')`. With a
 * `namespace`, keys are relative to it: `testTranslator('en', 'settings.system')('title')`.
 */
export function testTranslator(locale?: TestLocale): ReturnType<typeof createTranslator<typeof en>>;
export function testTranslator(locale: TestLocale, namespace: string): (key: string, values?: Record<string, unknown>) => string;
export function testTranslator(locale: TestLocale = 'en', namespace?: string): never {
  return createTranslator({ locale, messages: TEST_CATALOGS[locale] as typeof en, namespace: namespace as never }) as never;
}

/** What `testText()` returns: a `Text` as the page shows it, null and undefined passed through. */
export interface TestText {
  (text: Text): string;
  (text: Text | null): string | null;
  (text: Text | null | undefined): string | null | undefined;
}

/** A `Text` as the page shows it: a string as written, a `Message` translated with the test catalog. */
export function testText(locale: TestLocale = 'en'): TestText {
  const t = testTranslator(locale) as unknown as (key: string, values?: unknown) => string;
  return ((text: Text | null | undefined) =>
    text == null || typeof text === 'string' ? text : t(text.key, text.values)) as TestText;
}

/** The app's formatter in a language, in UTC, for the models that take one. */
export function testFormatter(locale: TestLocale = 'en'): Formatter {
  return createFormatter({ locale, timeZone: 'UTC' }) as Formatter;
}

/** Removes every cookie of the page (root and workspace paths): a test starts without a language choice. */
export function clearCookies(): void {
  for (const part of document.cookie.split(';')) {
    const name = part.split('=')[0].trim();
    if (!name) continue;
    document.cookie = `${name}=; Path=/; Max-Age=0`;
    document.cookie = `${name}=; Path=/workspace/w1; Max-Age=0`;
  }
}
