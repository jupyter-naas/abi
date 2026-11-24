import { NextResponse } from 'next/server';
import type { NextRequest } from 'next/server';
import { isPlatformSettingsPath, platformSettingsRedirect } from './app/settings/lib/redirects';
import { orgSettingsRedirect } from './app/organizations/[orgId]/settings/lib/redirects';
import { VIEW_FLAG_COOKIE, parseViewFlag } from './lib/view-flag';
import { WEB_PASS_COOKIE } from './lib/web-pass';
import {
  apiOriginFor,
  contentSecurityPolicy,
  isPagePath,
  newNonce,
  originsFrom,
  strictTransportSecurity,
} from './lib/security-headers';
import { serverRuntimeConfig } from './lib/server-runtime-config';

/**
 * Route protection, legacy redirects, and org-scoped routing.
 *
 * Routing hierarchy:
 *   /account/*                        -> authed
 *   /settings, /settings/{general,organizations,users,access,drives,system,activity,resources,data,tables}/... -> authed, Platform Settings
 *   /settings/<table>, /settings/modules, /settings/console, /settings/system/{data,traffic,traces,events},
 *   /workspace/[id]/admin/{system,events} -> redirected there (old links)
 *   /settings/roles, /organizations/[orgId]/settings/roles, /workspace/[id]/settings/permissions
 *                                     -> the Access page (or the person's page) they opened
 *   /organizations/[orgId]/settings   -> authed (/settings/{access,modules} -> /settings/policies)
 *   /org/[orgSlug]/login              -> public, org-branded login
 *   /org/[orgSlug]/workspace/[id]/... -> authed, rewritten to /workspace/[id]/...
 *   /auth/login                       -> public
 *   /workspace/[id]/...               -> authed
 *   /api/image-data, /api/link-preview, /api/maps/* -> a web pass (lib/web-pass.ts), in every mode
 *
 * Every page answers with a nonce Content-Security-Policy and, over https, HSTS
 * (lib/security-headers.ts, #904 G4): the nonce reaches the root layout as `x-nonce`,
 * and Next reads the request's policy to put it on its own scripts.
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
  return request.cookies.get('nexus-last-workspace')?.value || CONFIGURED_DEFAULT;
}

/** What a page's request carries on to the page: its nonce and policy (see `middleware`). */
type Forward = { request?: { headers: Headers } };

/** Remember the last workspace, except during a view: that cookie would outlive it. */
function rememberWorkspace(request: NextRequest, workspaceId: string, forward: Forward): NextResponse {
  const res = NextResponse.next(forward);
  if (!viewOf(request)) {
    res.cookies.set('nexus-last-workspace', workspaceId, { path: '/', maxAge: 60 * 60 * 24 * 30, sameSite: 'lax' });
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

/** A host as a URL's authority may carry it (name or IPv4, optional port): nothing else reaches the policy. */
const HOST = /^[A-Za-z0-9.-]{1,253}(?::\d{1,5})?$/;

/**
 * The origin the browser sees. A proxy in front of Next (Caddy, Traefik) says the
 * scheme and host it served (`X-Forwarded-Proto`, `X-Forwarded-Host`, else `Host`);
 * `next start` alone puts its own host in `nextUrl`.
 */
function pageOriginOf(request: NextRequest): string {
  const first = (name: string) => request.headers.get(name)?.split(',')[0]?.trim() || null;
  const forwarded = first('x-forwarded-proto');
  const protocol = forwarded === 'https' || forwarded === 'http' ? `${forwarded}:` : request.nextUrl.protocol;
  const host = [first('x-forwarded-host'), first('host')].find((h): h is string => !!h && HOST.test(h));
  return `${protocol}//${host ?? request.nextUrl.host}`;
}

export function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;
  if (!isPagePath(pathname)) return routeRequest(request, {});

  const pageOrigin = pageOriginOf(request);
  const development = process.env.NODE_ENV === 'development';
  const nonce = newNonce();
  // What the layout hands the page: the policy allows the API the page will call.
  const runtime = serverRuntimeConfig();
  const policy = contentSecurityPolicy({
    nonce,
    apiOrigin: apiOriginFor(pageOrigin, {
      runtimeUrl: runtime.apiUrl,
      envUrl: process.env.NEXT_PUBLIC_API_URL,
      environment: runtime.env,
    }),
    development,
    https: pageOrigin.startsWith('https:'),
    pageOrigin,
    extraConnect: [
      ...originsFrom(process.env.NEXUS_OLLAMA_URL || process.env.NEXT_PUBLIC_OLLAMA_URL),
      ...(development ? ['http://localhost:11434'] : []),
      ...originsFrom(process.env.NEXUS_CSP_CONNECT_SRC),
    ],
  });
  const headers = new Headers(request.headers);
  headers.set('x-nonce', nonce);
  headers.set('Content-Security-Policy', policy);

  const response = routeRequest(request, { request: { headers } });
  response.headers.set('Content-Security-Policy', policy);
  const hsts = strictTransportSecurity(pageOrigin);
  if (hsts) response.headers.set('Strict-Transport-Security', hsts);
  return response;
}

function routeRequest(request: NextRequest, forward: Forward): NextResponse {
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

  if (pathname.match(orgAuthRegex)) {
    return NextResponse.next(forward);
  }

  // Rewrite /org/[slug]/workspace/[id]/... -> /workspace/[id]/...
  // Browser URL is preserved; Next.js renders the workspace pages without duplication.
  const orgWsMatch = pathname.match(orgWorkspaceRegex);
  if (orgWsMatch) {
    const [, , workspaceId, rest] = orgWsMatch;
    const rewriteUrl = new URL(`/workspace/${workspaceId}${rest || ''}`, request.url);
    rewriteUrl.search = request.nextUrl.search;
    return NextResponse.rewrite(rewriteUrl, forward);
  }

  if (/^\/org\/[^/]+\/workspace\/?$/.test(pathname)) {
    return NextResponse.next(forward);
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
      hasAuthCookie ? `/workspace/${resolveDefaultWorkspace(request)}/chat` : '/auth/login',
      request.url,
    ));
  }

  const isProtectedRoute =
    pathname.startsWith('/workspace/') ||
    pathname.startsWith('/organizations/') ||
    pathname.startsWith('/account/') ||
    isPlatformSettingsPath(pathname) ||
    pathname === '/no-workspace' ||
    pathname.startsWith('/no-workspace/');
  const isAuthRoute = authRoutes.some(r => pathname === r || pathname.startsWith(`${r}/`));

  // In development auth is enforced client-side; still stamp the cookie so
  // production redirects work correctly after switching NODE_ENV.
  if (process.env.NODE_ENV === 'development') {
    const wsMatch = pathname.match(/^\/workspace\/([^/]+)/);
    if (wsMatch) return rememberWorkspace(request, wsMatch[1], forward);
    return NextResponse.next(forward);
  }

  if (isProtectedRoute && !hasAuthCookie) {
    const loginUrl = new URL('/auth/login', request.url);
    loginUrl.searchParams.set('redirect', pathname);
    return NextResponse.redirect(loginUrl);
  }

  if (isAuthRoute && hasAuthCookie) {
    return NextResponse.redirect(new URL(`/workspace/${resolveDefaultWorkspace(request)}/chat`, request.url));
  }

  const wsMatch = pathname.match(/^\/workspace\/([^/]+)/);
  if (wsMatch) return rememberWorkspace(request, wsMatch[1], forward);

  return NextResponse.next(forward);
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
