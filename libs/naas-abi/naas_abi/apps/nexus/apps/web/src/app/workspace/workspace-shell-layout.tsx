'use client';

import { Component, useEffect, useLayoutEffect, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { WorkspaceLayout } from '@/components/shell/workspace-layout';
import { CurrentWorkspaceOrchestrations } from '@/components/orchestrations/workspace-orchestrations';
import { CurrentWorkspaceAgentSessions } from '@/components/agent-session/workspace-agent-sessions';
import { CurrentWorkspaceWork } from '@/components/work/workspace-work';
import { ShellTitleProvider } from '@/components/shell/shell-title';
import { TopNavProvider } from '@/components/shell/topnav-content';
import { useWorkspaceStore } from '@/stores/workspace';
import { useWorkspacesReady } from '@/hooks/use-workspaces-ready';
import { PlatformLoader } from '@/components/shell/platform-loader';
import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';
import { clearAuthFlagCookie } from '@/lib/auth-session';
import { discardDeferredStorage } from '@/lib/deferred-storage';
import { hasSession, selectSession, useAuthStore } from '@/stores/auth';
import { isBenignBrowserNotice } from '@/lib/browser-notices';

// Catches unhandled promise rejections (not caught by React error boundaries)
// Next.js uses thrown sentinels (NEXT_REDIRECT, NEXT_NOT_FOUND) to drive
// navigation from Server Components. They are not real errors and must not
// surface in any user-facing error UI.
function isNextNavigationSentinel(reason: unknown): boolean {
  if (!reason) return false;
  const digest = (reason as { digest?: unknown }).digest;
  if (typeof digest === 'string' && digest.startsWith('NEXT_')) return true;
  const message = (reason as { message?: unknown }).message;
  if (typeof message === 'string' && (message === 'NEXT_REDIRECT' || message === 'NEXT_NOT_FOUND')) {
    return true;
  }
  return false;
}

function AsyncErrorCatcher() {
  const t = useTranslations('shell.layout');
  const tc = useTranslations('common');
  const [asyncError, setAsyncError] = useState<string | null>(null);

  useEffect(() => {
    const handleUnhandledRejection = (event: PromiseRejectionEvent) => {
      if (isNextNavigationSentinel(event.reason)) {
        event.preventDefault();
        return;
      }
      const msg = event.reason?.message || event.reason?.toString() || 'Unknown async error';
      const stack = event.reason?.stack || '';
      console.error('[NEXUS Unhandled Rejection]', msg, stack);
      setAsyncError(`${msg}\n\n${stack}`);
      event.preventDefault();
    };

    const handleError = (event: ErrorEvent) => {
      if (isNextNavigationSentinel(event.error) || event.message === 'Uncaught Error: NEXT_REDIRECT' || event.message === 'Uncaught Error: NEXT_NOT_FOUND') {
        return;
      }
      if (isBenignBrowserNotice(event.message)) return;
      console.error('[NEXUS Global Error]', event.message, event.error?.stack);
      setAsyncError(`${event.message}\n\n${event.error?.stack || ''}`);
    };

    window.addEventListener('unhandledrejection', handleUnhandledRejection);
    window.addEventListener('error', handleError);
    return () => {
      window.removeEventListener('unhandledrejection', handleUnhandledRejection);
      window.removeEventListener('error', handleError);
    };
  }, []);

  if (!asyncError) return null;

  return (
    <div style={{ position: 'fixed', bottom: 16, insetInlineEnd: 16, zIndex: 99999, maxWidth: 500, backgroundColor: '#1a1a2e', border: '2px solid #e94560', borderRadius: 8, padding: 16, boxShadow: '0 4px 20px rgba(0,0,0,0.5)' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
        <span style={{ color: '#ff6b6b', fontWeight: 'bold', fontSize: 14 }}>{t('asyncErrorTitle')}</span>
        <button onClick={() => setAsyncError(null)} aria-label={tc('dismiss')} style={{ color: '#a8a8a8', background: 'none', border: 'none', fontSize: 18, cursor: 'pointer' }}>x</button>
      </div>
      <pre style={{ color: '#a8a8a8', fontSize: 11, whiteSpace: 'pre-wrap', wordBreak: 'break-all', maxHeight: 200, overflow: 'auto', margin: 0 }}>{asyncError}</pre>
    </div>
  );
}

/** What the boundary below shows after a rendering crash: the error, Try again, or a clean sign-in. */
function CrashReport({ error, onRetry }: { error: Error | null; onRetry: () => void }) {
  const t = useTranslations('shell.layout');
  const tc = useTranslations('common');
  return (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100vh', width: '100vw', backgroundColor: '#1a1a2e', padding: 32 }}>
      <div style={{ maxWidth: 600, textAlign: 'center' }}>
        <h2 style={{ color: '#ff6b6b', fontSize: 24, fontWeight: 'bold', marginBottom: 16 }}>{t('crashTitle')}</h2>
        <div dir="ltr" style={{ backgroundColor: '#16213e', border: '1px solid #e94560', borderRadius: 8, padding: 16, textAlign: 'start', marginBottom: 16, maxHeight: 300, overflow: 'auto' }}>
          <p style={{ color: '#ff6b6b', fontSize: 14, fontWeight: 'bold', marginBottom: 8 }}>{error?.message}</p>
          <pre style={{ color: '#a8a8a8', fontSize: 11, whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
            {error?.stack}
          </pre>
        </div>
        <div style={{ display: 'flex', gap: 8, justifyContent: 'center' }}>
          <button
            onClick={onRetry}
            style={{ backgroundColor: '#e94560', color: 'white', border: 'none', borderRadius: 6, padding: '8px 20px', fontSize: 14, cursor: 'pointer' }}
          >
            {tc('tryAgain')}
          </button>
          <button
            onClick={() => {
              discardDeferredStorage(['nexus-workspace-storage']);
              localStorage.removeItem('nexus-workspace-storage');
              localStorage.removeItem('nexus-auth-storage');
              window.location.href = '/auth/login';
            }}
            style={{ backgroundColor: '#16213e', color: '#e94560', border: '1px solid #e94560', borderRadius: 6, padding: '8px 20px', fontSize: 14, cursor: 'pointer' }}
          >
            {t('clearCacheAndSignIn')}
          </button>
        </div>
      </div>
    </div>
  );
}

// Error boundary to catch React rendering crashes and show a useful message
class WorkspaceErrorBoundary extends Component<
  { children: React.ReactNode },
  { hasError: boolean; error: Error | null }
> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error) {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error('[WorkspaceErrorBoundary]', error, info.componentStack);
  }

  render() {
    if (this.state.hasError) {
      return (
        <>
          <CrashReport error={this.state.error} onRetry={() => this.setState({ hasError: false, error: null })} />
          <div hidden>{this.props.children}</div>
        </>
      );
    }
    return this.props.children;
  }
}

/** The workspace a `/workspace/<id>/…` path names, if any. */
export function workspaceIdOfPath(pathname: string | null): string | null {
  return pathname?.match(/^\/workspace\/([^/?#]+)/)?.[1] ?? null;
}

export function WorkspaceShellLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const t = useTranslations('shell');
  const pathname = usePathname();
  const router = useRouter();

  // Narrow selectors: this shell must not re-render on every streamed chat chunk.
  const workspaceCount = useWorkspaceStore((s) => s.workspaces.length);
  const token = useAuthStore(selectSession);
  const [authReady, setAuthReady] = useState(false);

  // Wait for the auth store to rehydrate from localStorage, then silently
  // validate / refresh the session. This layout sits above [workspaceId], so
  // switching workspaces does not remount it and does not re-run this gate.
  useEffect(() => {
    let cancelled = false;
    let started = false;

    const runAuth = async () => {
      if (started) return;
      started = true;
      // Persist already has the token. Paint the shell now; /me validates in
      // the background so every workspace page is not gated on that round-trip.
      // No token yet: wait for checkAuth in case a refresh cookie can recover.
      if (hasSession() && !cancelled) {
        setAuthReady(true);
      }
      await useAuthStore.getState().checkAuth();
      if (!cancelled) setAuthReady(true);
    };

    const unsub = useAuthStore.persist.onFinishHydration(() => {
      void runAuth();
    });

    if (useAuthStore.persist.hasHydrated()) {
      void runAuth();
    }

    return () => {
      cancelled = true;
      unsub();
    };
  }, []);

  useEffect(() => {
    if (authReady && !token) {
      // Drop stale middleware cookie so /auth/login is not bounced back here.
      clearAuthFlagCookie();
      const redirect = pathname && pathname.startsWith('/') ? pathname : '/';
      router.replace(`/auth/login?redirect=${encodeURIComponent(redirect)}`);
    }
  }, [authReady, token, router, pathname]);

  // The workspaces, read until the API answers them (it may still be starting): until then the
  // shell, its content saying so, in the platform's colors (#2063).
  const { ready: workspacesReady, retrying } = useWorkspacesReady(authReady && !!token);

  // Until they are read, the workspace is the one the URL names, not the one this browser last
  // used (#2063): its colors and its rail links, never another workspace's. Once read, the
  // [workspaceId] layout checks it (an unknown id, a slug).
  const urlWorkspaceId = workspaceIdOfPath(pathname);
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  useLayoutEffect(() => {
    if (workspacesReady || !urlWorkspaceId || urlWorkspaceId === currentWorkspaceId) return;
    useWorkspaceStore.getState().setCurrentWorkspace(urlWorkspaceId);
  }, [workspacesReady, urlWorkspaceId, currentWorkspaceId]);

  useEffect(() => {
    if (!workspacesReady || !token) return;
    if (workspaceCount === 0) {
      router.replace('/no-workspace');
    }
  }, [workspacesReady, token, workspaceCount, router]);

  // The shell shows once the session is known (#2063); its content waits for the workspaces, in
  // the platform's colors until the workspace's are known (`shellBrandColors`).
  const showShell = authReady && !!token;

  return (
    <WorkspaceErrorBoundary>
      <AsyncErrorCatcher />
      {/* `children` must appear in exactly ONE place in this tree. It used to be
          rendered here as well as inside the shell below, and because the two
          positions do not reconcile, React unmounted and remounted the entire
          page subtree the moment `showShell` flipped — every route fired all of
          its data fetches twice per load, the first time before auth was even
          ready. Render the spinner alone while the session is being checked; once it is,
          the shell, and the page inside it once the workspaces are read. */}
      {!showShell ? (
        <PlatformLoader retrying={retrying} />
      ) : (
        <ShellTitleProvider>
          <TopNavProvider>
            {/* The workspace's orchestrations, read once: the rail's badge, the panel, the page. */}
            <CurrentWorkspaceOrchestrations>
              {/* The person's agent sessions, read once: the rail's badge, the section, the page. */}
              <CurrentWorkspaceAgentSessions>
                {/* The workspace's Work state (projects, workflows, live changes), read while shown. */}
                <CurrentWorkspaceWork>
                  <WorkspaceLayout>
                    {workspacesReady ? (
                      children
                    ) : (
                      <FeatureRouteLoading message={retrying ? t('loading.platformRetrying') : t('loading.workspaces')} />
                    )}
                  </WorkspaceLayout>
                </CurrentWorkspaceWork>
              </CurrentWorkspaceAgentSessions>
            </CurrentWorkspaceOrchestrations>
          </TopNavProvider>
        </ShellTitleProvider>
      )}
    </WorkspaceErrorBoundary>
  );
}
