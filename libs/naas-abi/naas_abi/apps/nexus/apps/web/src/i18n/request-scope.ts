/**
 * What a request's language is asked of, from the page's path (#2186, D4). Pure: the middleware
 * hands the path to the request config (`PATHNAME_HEADER`), which reads the language of that scope.
 *
 * - `sign-in`: the sign-in pages. `/auth/*` names no organization (the browser's language);
 *   `/org/<slug>/auth/*` and `/org/<slug>/login` follow that organization.
 * - `workspace`: `/workspace/<id>/…` and `/org/<slug>/workspace/<id>/…` (an id or a slug).
 * - `organization`: `/organizations/<id>/…` (its settings pages) and `/org/<slug>` (its workspaces);
 *   `key` is an id or a slug, the route takes either.
 * - `elsewhere`: Account, Platform settings, no workspace: the last workspace opened.
 */
export type LanguageScope =
  | { kind: 'sign-in'; organizationSlug: string | null }
  | { kind: 'workspace'; workspace: string }
  | { kind: 'organization'; key: string }
  | { kind: 'elsewhere' };

function segments(pathname: string): string[] {
  const path = pathname.split(/[?#]/)[0] ?? '';
  return path
    .split('/')
    .filter(Boolean)
    .map((part) => {
      try {
        return decodeURIComponent(part);
      } catch {
        return part;
      }
    });
}

export function languageScope(pathname: string): LanguageScope {
  const [first, second, third, fourth] = segments(pathname);
  if (first === 'auth' || first === 'login') return { kind: 'sign-in', organizationSlug: null };
  if (first === 'org' && second) {
    if (third === 'auth' || third === 'login') return { kind: 'sign-in', organizationSlug: second };
    if (third === 'workspace' && fourth) return { kind: 'workspace', workspace: fourth };
    return { kind: 'organization', key: second };
  }
  if (first === 'workspace' && second) return { kind: 'workspace', workspace: second };
  if (first === 'organizations' && second) return { kind: 'organization', key: second };
  return { kind: 'elsewhere' };
}
