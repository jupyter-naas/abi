'use client';

import { useEffect, useLayoutEffect } from 'react';
import { useParams, usePathname, useRouter } from 'next/navigation';
import { getWorkspaceSwitchPath, isWorkspacePathAllowed, pathNeedsAgentCatalog, pathNeedsGraphExport } from '@/lib/feature-access';
import { GraphExportResume } from '@/components/graph/graph-export-resume';
import { useWorkspaceStore } from '@/stores/workspace';
import { selectSession, useAuthStore } from '@/stores/auth';
import { useWebPassReady } from '@/lib/use-web-pass-ready';
import { FeatureRouteLoading } from '@/components/shell/feature-route-loading';
import { DesktopOnlyGate } from '@/components/shell/desktop-only-gate';
import { desktopOnlyFeatureAt } from '@/components/shell/nav-registry';
import { useIsMobile } from '@/hooks/use-is-mobile';

export default function WorkspaceIdLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const params = useParams();
  const pathname = usePathname();
  const router = useRouter();
  const workspaceId = params.workspaceId as string;

  const workspaces = useWorkspaceStore((s) => s.workspaces);
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const setCurrentWorkspace = useWorkspaceStore((s) => s.setCurrentWorkspace);
  const syncWorkspaceConversations = useWorkspaceStore((s) => s.syncWorkspaceConversations);
  const contextPanelOpen = useWorkspaceStore((s) => s.contextPanelOpen);
  const token = useAuthStore(selectSession);
  // Maps, previews and logos load from this host's own routes, which need the web pass.
  const webPassReady = useWebPassReady();
  const currentWorkspace = workspaces.find((w) => w.id === workspaceId);
  // A phone shows a desktop-only feature as the gate, whichever of its pages is linked (#2100).
  const desktopOnly = useIsMobile() && pathname ? desktopOnlyFeatureAt(pathname, workspaceId) : null;

  // A page the role does not grant is never mounted: it would run (Tasks opens the chat pane)
  // until the redirect below lands.
  const blocked =
    !!pathname &&
    !!currentWorkspace &&
    !isWorkspacePathAllowed({
      pathname,
      role: currentWorkspace.currentUserRole,
      workspaceFlags: currentWorkspace.featureFlags,
    });

  // Before paint, so section pages fetch the target workspace instead of
  // rendering one frame against the previous id.
  useLayoutEffect(() => {
    if (workspaceId && workspaceId !== currentWorkspaceId && currentWorkspace) {
      setCurrentWorkspace(workspaceId);
    }
  }, [workspaceId, currentWorkspaceId, currentWorkspace, setCurrentWorkspace]);

  useEffect(() => {
    if (!workspaceId) return;
    if (!contextPanelOpen && !pathNeedsAgentCatalog(pathname)) return;
    void syncWorkspaceConversations(workspaceId);
  }, [workspaceId, pathname, contextPanelOpen, syncWorkspaceConversations]);

  // Unknown id: wait for a fresh list before bouncing. A stale in-memory
  // list used to send people to workspaces[0] on the first paint of a switch,
  // which cancelled navigation to a workspace that was already in the dropdown.
  useEffect(() => {
    if (!workspaceId) return;
    if (workspaces.some((w) => w.id === workspaceId)) return;

    let cancelled = false;
    void useWorkspaceStore.getState().fetchWorkspaces().then(async () => {
      if (cancelled) return;
      const list = useWorkspaceStore.getState().workspaces;
      if (list.some((w) => w.id === workspaceId)) return;
      const search = typeof window !== 'undefined' ? window.location.search : '';

      try {
        const { authFetch } = await import('@/stores/auth');
        const slugRes = await authFetch(
          `/api/workspaces/slug/${encodeURIComponent(workspaceId)}`,
        );
        if (slugRes.ok) {
          const row = (await slugRes.json()) as { id?: string };
          if (row?.id && !cancelled) {
            const suffix = (pathname || '').replace(`/workspace/${workspaceId}`, '') || '/home';
            router.replace(`/workspace/${row.id}${suffix}${search}`);
            return;
          }
        }
      } catch {
        // Unknown slug: fall through to the first workspace.
      }

      // A run its cleanup cancelled (a remount, as when the mobile shell takes
      // over, or a newer list) must not bounce: the run that replaced it
      // resolves the same URL.
      if (cancelled || list.length === 0) return;
      const fallback = list[0];
      router.replace(
        `${getWorkspaceSwitchPath({
          pathname: pathname || '',
          targetWorkspaceId: fallback.id,
          role: fallback.currentUserRole,
          workspaceFlags: fallback.featureFlags,
        })}${search}`,
      );
    });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, workspaces, pathname, router]);

  useEffect(() => {
    if (!blocked || !token) return;

    const blockedPath = encodeURIComponent(pathname);
    const notAvailablePath = `/workspace/${workspaceId}/not-available?from=${blockedPath}`;
    if (notAvailablePath !== pathname) {
      router.replace(notAvailablePath);
    }
  }, [blocked, token, workspaceId, pathname, router]);

  return (
    <>
      {pathNeedsGraphExport(pathname) && <GraphExportResume workspaceId={workspaceId} />}
      {/* The shell is there; its content says it loads until the pass is in hand (#2063). */}
      {desktopOnly ? <DesktopOnlyGate feature={desktopOnly} /> : webPassReady && !blocked ? children : <FeatureRouteLoading />}
    </>
  );
}
