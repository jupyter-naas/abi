'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import { File, Folder, MessageSquare } from 'lucide-react';
import { appsPath } from '@/app/workspace/[workspaceId]/apps/lib/apps-route';
import { filesBrowsePath, filesNavigationQuery } from '@/app/workspace/[workspaceId]/files/lib/files-route';
import { Header } from '@/components/shell/header';
import { useNavText } from '@/components/shell/nav-registry';
import { getWorkspacePath } from '@/components/shell/sidebar/utils';
import { useFeature } from '@/hooks/use-feature';
import { useFeatureEntryPath } from '@/hooks/use-feature-entry-path';
import { useDeskImageUrl } from '@/hooks/use-desk-image-url';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useAppsStore } from '@/stores/apps';
import { useFilesStore } from '@/stores/files';
import { useWorkspaceStore } from '@/stores/workspace';
import { fetchCurrentBackgroundImage, parseBackgroundImageUrl } from '@/lib/home-background';
import { cn } from '@/lib/utils';
import type { FeatureKey } from '@/lib/feature-access';
import { BackgroundImageDialog } from './components/background-image-dialog';
import { DeskWallpaper } from './components/desk-wallpaper';
import { HomeMenuBar } from './components/home-menu-bar';
import { HomeWidgets, type DeskIcon } from './components/home-widgets';
import { buildHomeFileMenuRows } from './home-desk-nav';
import { appsForHomeDesk } from './home-desk-apps';
import { deskSurfaceIcons, resolveDeskImageUrl, type DeskSurfaceId } from './home-desk';
import type { StarredItem } from '@/stores/files';

export default function HomePage() {
  const nav = useNavText();
  const router = useRouter();
  const isMobile = useIsMobile();
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const workspaces = useWorkspaceStore((s) => s.workspaces);
  const setActivePanelSection = useWorkspaceStore((s) => s.setActivePanelSection);
  const setKeepPanelClosedOnNextRoute = useWorkspaceStore((s) => s.setKeepPanelClosedOnNextRoute);
  const workspace = workspaces.find((w) => w.id === currentWorkspaceId) || null;
  const theme = workspace?.theme;
  const applyWorkspaceTheme = useWorkspaceStore((s) => s.applyWorkspaceTheme);
  const canEditBackground = workspace?.currentUserRole === 'owner' || workspace?.currentUserRole === 'admin';
  const [backgroundDialogOpen, setBackgroundDialogOpen] = useState(false);
  const themeBackgroundUrl = resolveDeskImageUrl(theme?.backgroundImageUrl);
  // The file lives in Workspace Files (.home). The theme URL is only the
  // pointer, and a restart used to clear it. When it is missing, ask the API
  // for the committed file and put the pointer back.
  const [driveBackgroundUrl, setDriveBackgroundUrl] = useState<string | undefined>();
  useEffect(() => {
    setDriveBackgroundUrl(undefined);
    if (!currentWorkspaceId || themeBackgroundUrl) return;
    let cancelled = false;
    void fetchCurrentBackgroundImage(currentWorkspaceId)
      .then((url) => {
        if (cancelled || !url) return;
        setDriveBackgroundUrl(url);
        applyWorkspaceTheme(currentWorkspaceId, { backgroundImageUrl: url });
      })
      .catch(() => {
        // Wallpaper is decoration: the desk colour stays.
      });
    return () => {
      cancelled = true;
    };
  }, [currentWorkspaceId, themeBackgroundUrl, applyWorkspaceTheme]);
  const backgroundUrl = themeBackgroundUrl || driveBackgroundUrl;
  // Framing rides in the URL; the image URL without it stays stable, so
  // re-framing does not refetch the image.
  const { imageUrl: backgroundImageUrl, framing: backgroundFraming } = parseBackgroundImageUrl(backgroundUrl);
  const deskImageUrl = useDeskImageUrl(backgroundImageUrl);
  const canChat = useFeature('chat');
  const canFiles = useFeature('files');
  const canApps = useFeature('apps');
  const canUseFeature = useCallback(
    (feature: FeatureKey) =>
      (feature === 'chat' && canChat) || (feature === 'files' && canFiles) || (feature === 'apps' && canApps),
    [canChat, canFiles, canApps],
  );
  const [editingWidgets, setEditingWidgets] = useState(false);
  useEffect(() => setEditingWidgets(false), [currentWorkspaceId]);
  const allConversations = useWorkspaceStore((s) => s.conversations);
  const syncWorkspaceConversations = useWorkspaceStore((s) => s.syncWorkspaceConversations);
  // The Recent conversations widget reads them: the workspace layout loads them only
  // for the chat pages and the context panel.
  useEffect(() => {
    if (currentWorkspaceId && canChat) void syncWorkspaceConversations(currentWorkspaceId);
  }, [currentWorkspaceId, canChat, syncWorkspaceConversations]);
  const recentConversations = useMemo(
    () =>
      allConversations
        .filter((c) => c.workspaceId === currentWorkspaceId && !c.archived && !c.isDraft)
        .sort((a, b) => new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime())
        .map((c) => ({ id: c.id, title: c.title, updatedAt: c.updatedAt })),
    [allConversations, currentWorkspaceId],
  );

  const fetchApps = useAppsStore((s) => s.fetchApps);
  const apps = useAppsStore((s) => s.apps);
  const starredItems = useFilesStore((s) => s.starredItems);
  const setStarredNavigation = useFilesStore((s) => s.setStarredNavigation);
  const featureEntryPath = useFeatureEntryPath();

  useEffect(() => {
    if (currentWorkspaceId) void fetchApps(currentWorkspaceId);
  }, [currentWorkspaceId, fetchApps]);

  const surfaceIcons = deskSurfaceIcons({ chat: canChat, files: canFiles });
  const desktopApps = appsForHomeDesk(apps);
  const desktopFiles = starredItems.filter((item) => item.workspaceId === currentWorkspaceId);

  const openSurface = useCallback(
    (section: DeskSurfaceId) => {
      if (!currentWorkspaceId) return;
      setActivePanelSection(section);
      // Where it was left in this tab, else its top (Files: All Views / Workspace Files).
      router.push(featureEntryPath(getWorkspacePath(currentWorkspaceId, `/${section}`)));
    },
    [currentWorkspaceId, router, setActivePanelSection, featureEntryPath],
  );

  const openApp = useCallback(
    (appId: string) => {
      if (!currentWorkspaceId) return;
      setActivePanelSection(null);
      setKeepPanelClosedOnNextRoute(true);
      router.push(appsPath(currentWorkspaceId, appId));
    },
    [currentWorkspaceId, router, setActivePanelSection, setKeepPanelClosedOnNextRoute],
  );

  const openStarred = useCallback(
    (item: StarredItem) => {
      if (!currentWorkspaceId) return;
      const folderPath = item.type === 'folder'
        ? item.path
        : item.path.includes('/')
          ? item.path.substring(0, item.path.lastIndexOf('/'))
          : '';
      // The URL of where it goes (a bare /files would open the default view once it lands).
      const url = filesNavigationQuery(useFilesStore.getState(), { source: item.source, path: folderPath });
      setStarredNavigation({
        source: item.source,
        path: folderPath,
        ...(item.type === 'folder' ? {} : { previewPath: item.path }),
        url,
      });
      setActivePanelSection('files');
      router.push(
        `${isMobile ? filesBrowsePath(currentWorkspaceId) : getWorkspacePath(currentWorkspaceId, '/files')}?${url}`,
      );
    },
    [
      currentWorkspaceId,
      isMobile,
      router,
      setActivePanelSection,
      setStarredNavigation,
    ],
  );

  const openConversation = useCallback(
    (conversationId: string) => {
      if (!currentWorkspaceId) return;
      setActivePanelSection('chat');
      router.push(getWorkspacePath(currentWorkspaceId, `/chat/${conversationId}`));
    },
    [currentWorkspaceId, router, setActivePanelSection],
  );

  const fileMenuRows = useMemo(() => {
    if (!currentWorkspaceId) return [];
    return buildHomeFileMenuRows({
      workspaceId: currentWorkspaceId,
      isMobile,
      surfaces: surfaceIcons,
      surfaceLabel: (section) => nav.label(section),
      apps,
      starredItems: desktopFiles,
      onOpenSurface: openSurface,
      onOpenApp: openApp,
      onOpenStarred: openStarred,
    });
  }, [
    nav,
    currentWorkspaceId,
    isMobile,
    surfaceIcons,
    apps,
    desktopFiles,
    openSurface,
    openApp,
    openStarred,
  ]);

  const deskIcons: DeskIcon[] = [
    ...surfaceIcons.map((section) => ({
      key: `surface:${section}`,
      node: (
        <button
          type="button"
          className="flex w-[88px] flex-col items-center gap-3 text-white"
          onClick={() => openSurface(section)}
          title={nav.label(section)}
        >
          <span className="flex h-14 w-14 items-center justify-center bg-black/35 shadow-lg">
            {section === 'chat' ? <MessageSquare size={28} /> : <Folder size={28} />}
          </span>
          <span className="w-full break-words text-center text-[11px] font-medium leading-tight [text-shadow:0_1px_2px_rgba(0,0,0,0.8)]">
            {nav.label(section)}
          </span>
        </button>
      ),
    })),
    ...desktopApps.map((app) => ({
      key: `app:${app.app_id}`,
      node: (
        <button
          type="button"
          className="flex w-[88px] flex-col items-center gap-3 text-white"
          onClick={() => openApp(app.app_id)}
          title={app.name}
        >
          {app.avatar_url ? (
            <span className="relative h-14 w-14 overflow-hidden p-0 shadow-lg">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={app.avatar_url} alt="" className="absolute inset-0 h-full w-full object-cover" />
            </span>
          ) : (
            <span className="flex h-14 w-14 items-center justify-center bg-black/35 text-2xl shadow-lg">
              {app.icon_emoji || app.name.slice(0, 1)}
            </span>
          )}
          <span className="w-full break-words text-center text-[11px] font-medium leading-tight [text-shadow:0_1px_2px_rgba(0,0,0,0.8)]">
            {app.name}
          </span>
        </button>
      ),
    })),
    ...desktopFiles.map((item) => ({
      key: `starred:${item.workspaceId}:${item.source}:${item.path}`,
      node: (
        <button
          type="button"
          className="flex w-[88px] flex-col items-center gap-3 text-white"
          onClick={() => openStarred(item)}
          title={item.path}
        >
          <span className="flex h-14 w-14 items-center justify-center bg-black/35 shadow-lg">
            {item.type === 'folder' ? <Folder size={28} /> : <File size={28} />}
          </span>
          <span className="w-full break-words text-center text-[11px] font-medium leading-tight [text-shadow:0_1px_2px_rgba(0,0,0,0.8)]">
            {item.name}
          </span>
        </button>
      ),
    })),
  ];

  const desk = currentWorkspaceId ? (
    <HomeWidgets
      icons={deskIcons}
      workspaceId={currentWorkspaceId}
      canEdit={canEditBackground}
      editing={editingWidgets}
      onEditingChange={setEditingWidgets}
      canUse={canUseFeature}
      isMobile={isMobile}
      data={{
        conversations: recentConversations,
        starred: desktopFiles,
        apps: desktopApps,
        onOpenConversation: openConversation,
        onOpenStarred: openStarred,
        onOpenApp: openApp,
      }}
    />
  ) : null;

  return (
    <div className="flex h-full flex-col">
      <Header
        title={workspace?.name || nav.label('home')}
        nav={
          <HomeMenuBar
            fileMenuRows={fileMenuRows}
            canEditBackground={canEditBackground}
            onEditBackground={() => setBackgroundDialogOpen(true)}
            onEditWidgets={() => setEditingWidgets(true)}
          />
        }
      />
      {currentWorkspaceId && (
        <BackgroundImageDialog
          open={backgroundDialogOpen}
          workspaceId={currentWorkspaceId}
          currentBackgroundUrl={backgroundUrl}
          onClose={() => setBackgroundDialogOpen(false)}
          onSaved={(backgroundImageUrl) => applyWorkspaceTheme(currentWorkspaceId, { backgroundImageUrl })}
          onRemoved={() => applyWorkspaceTheme(currentWorkspaceId, { backgroundImageUrl: '' })}
        />
      )}
      <div className="relative min-h-0 flex-1 overflow-hidden">
        <DeskWallpaper
          imageUrl={deskImageUrl}
          framing={backgroundFraming}
          className="absolute inset-0"
        />
        <div className="relative z-10 h-full w-full">{desk}</div>
      </div>
    </div>
  );
}
