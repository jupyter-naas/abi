import { cache } from 'react';
import { cookies, headers } from 'next/headers';
import { getRequestConfig } from 'next-intl/server';
import { fetchTenantBranding } from '@/lib/tenant-branding';
import { LANGUAGE_COOKIE, ORG_LANGUAGE_COOKIE } from './config';
import { loadMessages } from './messages';
import { negotiateLocale, resolveLocale } from './resolve';

/**
 * The language of a request (D4) and its catalog, read by next-intl (`next.config.js` names this
 * file). No language in the URL (D3): the person's choice and the organization's default come as
 * cookies, the platform's default from `/api/tenant`, then the browser's `Accept-Language`.
 */
export const readLocaleInputs = cache(async () => {
  const [cookieStore, headerStore, tenant] = await Promise.all([cookies(), headers(), fetchTenantBranding()]);
  return {
    choice: cookieStore.get(LANGUAGE_COOKIE)?.value ?? null,
    // Sent only on the workspace's own path (`/workspace/<id>`): outside a workspace it is absent.
    organization: cookieStore.get(ORG_LANGUAGE_COOKIE)?.value ?? null,
    platform: tenant.defaultLanguage,
    acceptLanguage: headerStore.get('accept-language'),
  };
});

export default getRequestConfig(async () => {
  const inputs = await readLocaleInputs();
  const locale = resolveLocale(inputs);
  return {
    locale,
    messages: await loadMessages(locale),
  };
});

/** What the browser needs to decide the language as the server did (`LocaleSync`). */
export async function readServerLocaleDefaults() {
  const inputs = await readLocaleInputs();
  return { platform: inputs.platform, browser: negotiateLocale(inputs.acceptLanguage) };
}
