import { createTranslator, type AbstractIntlMessages } from 'next-intl';
import { DEFAULT_LOCALE, type RenderLocale } from './config';

/**
 * Every namespace the browser has received on this page, in its language: what code outside a
 * provider (the toast stack at the root, a store) translates a `Message` with. Browser only: on the
 * server, one module serves every request, so nothing is kept there.
 */
let locale: RenderLocale = DEFAULT_LOCALE;
let messages: AbstractIntlMessages = {};
let translator: ReturnType<typeof createTranslator> | null = null;

export function registerMessages(nextLocale: RenderLocale, added: AbstractIntlMessages): void {
  if (typeof window === 'undefined') return;
  if (nextLocale !== locale) {
    locale = nextLocale;
    messages = {};
  }
  let changed = false;
  for (const [namespace, value] of Object.entries(added)) {
    if (messages[namespace] !== value) {
      changed = true;
      break;
    }
  }
  if (!changed && translator) return;
  messages = { ...messages, ...added };
  translator = null;
}

/** The registered catalog's translator (built once per change). */
export function registeredTranslator(): ReturnType<typeof createTranslator> {
  translator ??= createTranslator({
    locale,
    messages,
    // A key whose namespace this page has not received: its key, as next-intl shows a missing one.
    onError: () => undefined,
    getMessageFallback: ({ namespace, key }) => [namespace, key].filter(Boolean).join('.'),
  });
  return translator;
}

/** The locale the browser renders in (the root provider's). */
export function registeredLocale(): RenderLocale {
  return locale;
}

/** Tests: forget what was registered. */
export function resetRegistry(): void {
  locale = DEFAULT_LOCALE;
  messages = {};
  translator = null;
}
