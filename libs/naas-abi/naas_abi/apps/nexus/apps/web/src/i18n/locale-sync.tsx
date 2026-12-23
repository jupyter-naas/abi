'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { useAuthStore } from '@/stores/auth';
import { isLanguageCode, isPseudoLocale } from './config';
import { readLanguageChoice, writeLanguageChoice } from './locale-cookies';

/**
 * Mirrors the account's language in the `nexus-language` cookie, so the server renders the first
 * paint in it (the root layout renders this). The account's language (`GET /api/auth/me`) is the
 * same on every device; the cookie is this browser's copy of it. When they differ (a person who
 * signs in on a new device, or who changed it on another), the cookie follows the account and the
 * server renders the page again in the right language (`router.refresh()`).
 *
 * A change made in Nexus at any level (the person's, a workspace's, an organization's) does not
 * come through here: it reloads the page (`reload.ts`).
 */
export function LocaleSync() {
  const router = useRouter();
  // During a view ("View as") the page shows the person, in the viewer's language.
  const accountLanguage = useAuthStore((s) => (s.view ? s.viewer : s.user)?.language);
  // The person kept in this browser comes back before the server's answer, with the language they
  // had then: only a session read by this page (it brings the token) says the account's language.
  const isSessionRead = useAuthStore((s) => s.csrfToken !== null);

  // The account's choice wins over what this browser held (another person, another device's pick).
  // Unknown (`undefined`: not read yet) changes nothing; a pseudo-language is a browser's own.
  useEffect(() => {
    if (!isSessionRead || accountLanguage === undefined) return;
    if (isPseudoLocale(readLanguageChoice())) return;
    if (writeLanguageChoice(isLanguageCode(accountLanguage) ? accountLanguage : null)) router.refresh();
  }, [isSessionRead, accountLanguage, router]);

  return null;
}
