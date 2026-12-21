'use client';

import { useEffect, useRef, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { useLocale } from 'next-intl';
import { useAuthStore } from '@/stores/auth';
import { isLocale, PSEUDO_LOCALE, type Locale } from './config';
import {
  LOCALE_INPUTS_CHANGED,
  readLanguageChoice,
  readOrganizationLanguage,
  writeLanguageChoice,
} from './locale-cookies';
import { resolveLocale } from './resolve';

/**
 * Keeps the page in the language D4 gives it, in the browser (the root layout renders it):
 *
 * - the account's language (`GET /api/auth/me`, the same on every device) is mirrored in the
 *   `nexus-language` cookie, so the next first paint is in it;
 * - when what decides the language changed (that cookie, a workspace's organization default, a
 *   client-side navigation in or out of a workspace), the server renders the page again in the new
 *   language (`router.refresh()`): no full reload, no flash.
 *
 * `platform` and `browser` are the server's (the configuration's default, and the browser's
 * `Accept-Language` matched to the languages Nexus has).
 */
export function LocaleSync({ platform, browser }: { platform: Locale | null; browser: Locale | null }) {
  const locale = useLocale();
  const pathname = usePathname();
  const router = useRouter();
  // During a view ("View as") the page shows the person, in the viewer's language.
  const accountLanguage = useAuthStore((s) => (s.view ? s.viewer : s.user)?.language);
  const [inputsVersion, setInputsVersion] = useState(0);
  const refreshedFor = useRef<string | null>(null);

  useEffect(() => {
    const changed = () => setInputsVersion((v) => v + 1);
    window.addEventListener(LOCALE_INPUTS_CHANGED, changed);
    return () => window.removeEventListener(LOCALE_INPUTS_CHANGED, changed);
  }, []);

  // The account's choice wins over what this browser held (another person, another device's pick).
  // Unknown (`undefined`: not read yet) changes nothing; the pseudo-language is a browser's own.
  useEffect(() => {
    if (accountLanguage === undefined) return;
    if (readLanguageChoice() === PSEUDO_LOCALE) return;
    writeLanguageChoice(isLocale(accountLanguage) ? accountLanguage : null);
  }, [accountLanguage]);

  useEffect(() => {
    const expected = resolveLocale({
      choice: readLanguageChoice(),
      organization: readOrganizationLanguage(),
      platform,
      acceptLanguage: browser,
    });
    if (expected === locale) {
      refreshedFor.current = null;
      return;
    }
    // Once per target: a server that still answers another language must not loop.
    const target = `${expected}:${pathname}`;
    if (refreshedFor.current === target) return;
    refreshedFor.current = target;
    router.refresh();
  }, [locale, pathname, platform, browser, inputsVersion, router]);

  return null;
}
