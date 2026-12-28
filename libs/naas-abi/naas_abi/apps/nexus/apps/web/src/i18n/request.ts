import { cache } from 'react';
import { cookies, headers } from 'next/headers';
import { getRequestConfig } from 'next-intl/server';
import { LANGUAGE_COOKIE, LANGUAGE_SAVED_COOKIE, LAST_WORKSPACE_COOKIE, PATHNAME_HEADER } from './config';
import { loadMessages } from './messages';
import { languageScope } from './request-scope';
import { platformLanguages } from './platform-languages';
import { type LocaleInputs, resolveLocale } from './resolve';
import { organizationLanguage, savedStamp, workspaceLanguage } from './scope-language';

/**
 * What the language of a request is decided from (D4, #2186). No language in the URL (D3): the
 * person's choice is a cookie (mirrored from their account); the workspace's or the organization's
 * language is read from the API's public language routes (`scope-language.ts`) for the scope the
 * middleware names (`PATHNAME_HEADER`); outside a workspace, the last workspace opened applies.
 */
export const readLocaleInputs = cache(async (): Promise<LocaleInputs> => {
  const [cookieStore, headerStore] = await Promise.all([cookies(), headers()]);
  const person = cookieStore.get(LANGUAGE_COOKIE)?.value ?? null;
  const stamp = savedStamp(cookieStore.get(LANGUAGE_SAVED_COOKIE)?.value);
  const scope = languageScope(headerStore.get(PATHNAME_HEADER) ?? '');

  switch (scope.kind) {
    case 'sign-in':
      return {
        person,
        isAnonymousSignIn: true,
        organization: scope.organizationSlug ? await organizationLanguage(scope.organizationSlug, stamp) : null,
        acceptLanguage: headerStore.get('accept-language'),
      };
    case 'workspace':
      return { person, workspace: await workspaceLanguage(scope.workspace, stamp) };
    case 'organization':
      return { person, organization: await organizationLanguage(scope.key, stamp) };
    case 'elsewhere': {
      const last = cookieStore.get(LAST_WORKSPACE_COOKIE)?.value;
      return { person, workspace: last ? await workspaceLanguage(last, stamp) : null };
    }
  }
});

/**
 * The languages Nexus has for this request: the catalogs' and those an administrator added, each
 * with the revision of its edited texts (Platform settings › Language, #2193).
 */
export const requestLanguages = cache(async () =>
  platformLanguages(savedStamp((await cookies()).get(LANGUAGE_SAVED_COOKIE)?.value))
);

export default getRequestConfig(async () => {
  const [inputs, languages] = await Promise.all([readLocaleInputs(), requestLanguages()]);
  const locale = resolveLocale({ ...inputs, locales: languages.map(({ code }) => code) });
  return {
    locale,
    messages: await loadMessages(locale, languages),
  };
});
