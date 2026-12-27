import { NextResponse } from 'next/server';
import type { NextRequest } from 'next/server';
import { isPlatformSettingsPath, platformSettingsRedirect } from './app/settings/lib/redirects';
import { orgSettingsRedirect } from './app/organizations/[orgId]/settings/lib/redirects';
import { graphHomeRedirect } from './app/workspace/[workspaceId]/graph/redirect';
import { VIEW_FLAG_COOKIE, parseViewFlag } from './lib/view-flag';
import { LAST_WORKSPACE_COOKIE, PATHNAME_HEADER } from './i18n/config';
import { WEB_PASS_COOKIE } from './lib/web-pass';

/**
 * Route protection, legacy redirects, and org-scoped routing.
 *
 * Routing hierarchy:
 *   /account/*                        -> authed
 *   /inbox                            -> authed (the notifications inbox on a phone)
 *   /sw.js, /manifest.webmanifest     -> public (the push service worker, the web app manifest)
 *   /settings, /settings/{general,organizations,users,access,drives,system,activity,resources,data,tables}/... -> authed, Platform Settings
 *   /settings/<table>, /settings/modules, /settings/console, /settings/system/{data,traffic,traces,events},
 *   /workspace/[id]/admin/{system,events} -> redirected there (old links)
 *   /settings/roles, /organizations/[orgId]/settings/roles, /workspace/[id]/settings/permissions
 *                                     -> the Access page (or the person's page) they opened
 *   /organizations/[orgId]/settings   -> authed (/settings/access -> /settings/policies)
 *   /org/[orgSlug]/login              -> public, org-branded login
 *   /org/[orgSlug]/workspace/[id]/... -> authed, rewritten to /workspace/[id]/...
 *   /auth/login                       -> public
 *   /workspace/[id]/...               -> authed
 *   /api/image-data, /api/link-preview, /api/maps/* -> a web pass (lib/web-pass.ts), in every mode
 *
 * Workspace redirect priority:
 *   1. nexus-last-workspace cookie
 *   2. DEFAULT_WORKSPACE env var (server-side, runtime — no NEXT_PUBLIC_ prefix)
 *   3. 'primary'
 */

const CONFIGURED_DEFAULT = process.env.DEFAULT_WORKSPACE || 'primary';

/** The flag of a running view ("View as"): the browser keeps nothing of it, and lands in its workspace. */
function viewOf(request: NextRequest) {
  return parseViewFlag(request.cookies.get(VIEW_FLAG_COOKIE)?.value);
}

function resolveDefaultWorkspace(request: NextRequest): string {
  const view = viewOf(request);
  if (view) return view.workspaceId || CONFIGURED_DEFAULT;
  return request.cookies.get(LAST_WORKSPACE_COOKIE)?.value || CONFIGURED_DEFAULT;
}

/** Remember the last workspace, except during a view: that cookie would outlive it. */
function rememberWorkspace(request: NextRequest, workspaceId: string, forwarded: { headers: Headers }): NextResponse {
  const res = NextResponse.next({ request: forwarded });
  if (!viewOf(request)) {
    res.cookies.set(LAST_WORKSPACE_COOKIE, workspaceId, { path: '/', maxAge: 60 * 60 * 24 * 30, sameSite: 'lax' });
  }
  return res;
}

const legacyRoutes = ['/home', '/maps', '/chat', '/search', '/lab', '/ontology', '/graph', '/apps', '/marketplace', '/help', '/files', '/settings'];

// Platform Settings owns /settings and its sections (isPlatformSettingsPath); old
// table pages and System links redirect
// into them, and the legacy workspace settings links (/settings/members, ...) keep
// redirecting to the workspace.

/** A workspace's Members page became Users: `<workspace>/settings/members[/...]` → `.../users[/...]`. */
const WORKSPACE_MEMBERS = /^((?:\/org\/[^/]+)?\/workspace\/[^/]+\/settings\/)members(\/.*)?$/;

export function workspaceUsersRedirect(pathname: string): string | null {
  const match = WORKSPACE_MEMBERS.exec(pathname);
  return match ? `${match[1]}users${match[2] ?? ''}` : null;
}

const authRoutes = ['/auth/login', '/login'];

const orgWorkspaceRegex = /^\/org\/([^/]+)\/workspace\/([^/]+)(\/.*)?$/;
const orgAuthRegex = /^\/org\/([^/]+)\/login(\/.*)?$/;

/** The server routes that fetch on a page's behalf: never for an anonymous caller. */
function needsWebPass(pathname: string): boolean {
  return (
    pathname === '/api/image-data' ||
    pathname === '/api/link-preview' ||
    (pathname.startsWith('/api/maps/') && !pathname.startsWith('/api/maps/custom/'))
  );
}

/**
 * The request the page is rendered for carries its own path (`PATHNAME_HEADER`): the language of
 * a page depends on where it is (a workspace, an organization, the sign-in page), and the server
 * renders it from the rewritten path (`i18n/request.ts`, `i18n/request-scope.ts`). Set here for
 * every request, so a client cannot choose it for another.
 */
export function proxy(request: NextRequest) {
  const headers = new Headers(request.headers);
  headers.set(PATHNAME_HEADER, request.nextUrl.pathname);
  return route(request, { headers });
}

function route(request: NextRequest, forwarded: { headers: Headers }) {
  const { pathname } = request.nextUrl;

  // Before the org rewrite: /org/<slug>/workspace/<id>/admin/system moved too.
  const moved =
    platformSettingsRedirect(pathname, request.nextUrl.search) ??
    orgSettingsRedirect(pathname, request.nextUrl.search);
  if (moved) {
    return NextResponse.redirect(new URL(workspaceUsersRedirect(moved) ?? moved, request.url));
  }
  const users = workspaceUsersRedirect(pathname);
  if (users) {
    const url = new URL(users, request.url);
    url.search = request.nextUrl.search;
    return NextResponse.redirect(url);
  }
  const graphHome = graphHomeRedirect(pathname, request.nextUrl.search);
  if (graphHome) {
    return NextResponse.redirect(new URL(graphHome, request.url));
  }

  if (pathname.match(orgAuthRegex)) {
    return NextResponse.next({ request: forwarded });
  }

  // Rewrite /org/[slug]/workspace/[id]/... -> /workspace/[id]/...
  // Browser URL is preserved; Next.js renders the workspace pages without duplication.
  const orgWsMatch = pathname.match(orgWorkspaceRegex);
  if (orgWsMatch) {
    const [, , workspaceId, rest] = orgWsMatch;
    const rewriteUrl = new URL(`/workspace/${workspaceId}${rest || ''}`, request.url);
    rewriteUrl.search = request.nextUrl.search;
    return NextResponse.rewrite(rewriteUrl, { request: forwarded });
  }

  if (/^\/org\/[^/]+\/workspace\/?$/.test(pathname)) {
    return NextResponse.next({ request: forwarded });
  }

  if (/^\/org\/[^/]+\/?$/.test(pathname)) {
    const orgSlug = pathname.split('/')[2];
    return NextResponse.redirect(new URL(`/org/${orgSlug}/workspace`, request.url));
  }

  if (pathname === '/login') {
    const newUrl = new URL('/auth/login', request.url);
    newUrl.search = request.nextUrl.search;
    return NextResponse.redirect(newUrl);
  }

  const isLegacyRoute =
    !isPlatformSettingsPath(pathname) &&
    legacyRoutes.some(r => pathname === r || pathname.startsWith(`${r}/`));
  if (isLegacyRoute) {
    const target = `/workspace/${resolveDefaultWorkspace(request)}${pathname}`;
    const newUrl = new URL(workspaceUsersRedirect(target) ?? target, request.url);
    newUrl.search = request.nextUrl.search;
    return NextResponse.redirect(newUrl);
  }

  const hasAuthCookie = request.cookies.has('nexus-auth-flag');

  // The routes that fetch for a page answer signed-in users only. Each checks the
  // web pass with the API (lib/web-pass-server.ts); a request without one stops here,
  // in development too.
  if (needsWebPass(pathname) && !request.cookies.has(WEB_PASS_COOKIE)) {
    return NextResponse.json(
      { error: 'Not authenticated' },
      { status: 401, headers: { 'Cache-Control': 'private, no-store' } },
    );
  }

  // Custom Maps feeds are deployment-registered and may carry private data:
  // return 401 JSON (not a login redirect) when unauthenticated. Route handlers
  // still require a real session; this blocks anonymous curl.
  const isProtectedMapsApi = pathname.startsWith('/api/maps/custom/');
  if (isProtectedMapsApi && process.env.NODE_ENV !== 'development' && !hasAuthCookie) {
    return NextResponse.json(
      { error: 'Not authenticated', pins: [], count: 0 },
      { status: 401, headers: { 'Cache-Control': 'private, no-store' } },
    );
  }

  if (pathname === '/') {
    return NextResponse.redirect(new URL(
      hasAuthCookie ? `/workspace/${resolveDefaultWorkspace(request)}/home` : '/auth/login',
      request.url,
    ));
  }

  const isProtectedRoute =
    pathname.startsWith('/workspace/') ||
    pathname.startsWith('/organizations/') ||
    pathname.startsWith('/account/') ||
    pathname === '/inbox' ||
    pathname.startsWith('/inbox/') ||
    isPlatformSettingsPath(pathname) ||
    pathname === '/no-workspace' ||
    pathname.startsWith('/no-workspace/');
  const isAuthRoute = authRoutes.some(r => pathname === r || pathname.startsWith(`${r}/`));

  // In development auth is enforced client-side; still stamp the cookie so
  // production redirects work correctly after switching NODE_ENV.
  if (process.env.NODE_ENV === 'development') {
    const wsMatch = pathname.match(/^\/workspace\/([^/]+)/);
    if (wsMatch) return rememberWorkspace(request, wsMatch[1], forwarded);
    return NextResponse.next({ request: forwarded });
  }

  if (isProtectedRoute && !hasAuthCookie) {
    const loginUrl = new URL('/auth/login', request.url);
    loginUrl.searchParams.set('redirect', pathname);
    return NextResponse.redirect(loginUrl);
  }

  if (isAuthRoute && hasAuthCookie) {
    return NextResponse.redirect(new URL(`/workspace/${resolveDefaultWorkspace(request)}/home`, request.url));
  }

  const wsMatch = pathname.match(/^\/workspace\/([^/]+)/);
  if (wsMatch) return rememberWorkspace(request, wsMatch[1], forwarded);

  return NextResponse.next({ request: forwarded });
}

export const config = {
  matcher: [
    /*
     * Match all request paths except:
     * - _next/static (static files)
     * - _next/image (image optimization files)
     * - favicon.ico (favicon file)
     * - public files (public folder)
     */
    '/((?!_next/static|_next/image|favicon.ico|.*\\.(?:svg|png|jpg|jpeg|gif|webp)$).*)',
  ],
};
