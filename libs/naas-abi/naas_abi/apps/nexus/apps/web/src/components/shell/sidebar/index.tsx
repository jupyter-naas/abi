'use client';

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { MoreHorizontal } from 'lucide-react';
import { useRouter, usePathname } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { mayLeave } from '@/lib/leave-guard';
import { useFeatures } from '@/hooks/use-feature';
import { useWorkspaceStore, type SidebarSection } from '@/stores/workspace';
import { useFilesStore } from '@/stores/files';
import {
  DEFAULT_NAV_ORDER,
  dragThresholdPx,
  insertIndexFromPoint,
  layoutDockNav,
  LIFT_HOLD_MS,
  mergeNavOrder,
  moveNavItem,
  shiftForReorder,
} from '@/lib/sidebar-nav';
import { isOfficeNestedPath } from './office-tree';
import { getWorkspacePath } from './utils';
import { panelFromPathChange } from '../home-route';
import { DOCK_WIDTH_MIN, dockShowsLabels, TABLET_DOCK_ITEMS } from '@/lib/shell-columns';
import { ColumnResizeHandle, useColumnResize } from '@/components/ui/split-pane';
import { pastInlineEnd } from '../beside';
import { DockProfile } from './dock-profile';
import { prefetchSectionPanel } from './section-panel';
import { createHoverIntent, prefetchSectionData } from '@/lib/feature-list-prefetch';
import { awayFromDashboard, dashboardHref } from '@/lib/orchestrations-sidebar';
import { RailBadgeMark, useRailBadges, useRailLabel } from './rail-badge';
import { WorkspaceSwitcher } from '../workspace-switcher';
import { useSettingsHref } from '@/hooks/use-avatar-settings-links';
import { useFeatureEntryPath } from '@/hooks/use-feature-entry-path';
import { readViewport } from '@/lib/use-viewport';
import { isTabletShell, useIsTabletShell } from '../shell-panes';
import { isNavFeatureOn, isNavFeaturePath, navEntries, navFeature, navHomePath, NAV_FEATURES, useNavText, type NavFeature } from '../nav-registry';

// CSS values (kept out of the JSX conditionals, which the i18n guard reads as text).
const ITEM_TRANSITION = 'transform 160ms ease';
const translateY = (px: number) => `translateY(${px}px)`;

export function Sidebar() {
  const navText = useNavText();
  const t = useTranslations('shell.sidebar.dock');
  const tc = useTranslations('common');
  const railLabel = useRailLabel();
  const [mounted, setMounted] = useState(false);
  const [draggingId, setDraggingId] = useState<SidebarSection | null>(null);
  const [pressedId, setPressedId] = useState<SidebarSection | null>(null);
  const [dropIndex, setDropIndex] = useState<number | null>(null);
  const [hoverTip, setHoverTip] = useState<{
    id: string;
    label: string;
    description: string;
    top: number;
    start: number;
  } | null>(null);
  const [navMeasure, setNavMeasure] = useState<{ available: number; item: number; padding: number } | null>(null);
  const [moreOpen, setMoreOpen] = useState(false);
  // Section the user just clicked, highlighted before the route commits so the
  // dock answers the click immediately instead of after the page renders.
  const [pendingSection, setPendingSection] = useState<{ id: SidebarSection; from: string } | null>(null);
  const [morePos, setMorePos] = useState<{ top: number; start: number; maxHeight: number } | null>(null);
  const navRef = useRef<HTMLElement>(null);
  const moreBtnRef = useRef<HTMLButtonElement>(null);
  const moreMenuRef = useRef<HTMLDivElement>(null);
  const ghostRef = useRef<HTMLDivElement>(null);
  const holdTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const dropIndexRef = useRef<number | null>(null);
  const itemDragRef = useRef<{
    id: SidebarSection;
    fromIndex: number;
    startX: number;
    startY: number;
    originLeft: number;
    originTop: number;
    width: number;
    height: number;
    slot: number;
    origins: number[];
    sizes: number[];
    pointerId: number;
    lifted: boolean;
    lastX: number;
    lastY: number;
  } | null>(null);
  const didDragRef = useRef(false);
  const panelTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const router = useRouter();
  const pathname = usePathname();

  // Field selectors, not the whole store: the dock used to re-render on every
  // workspace/files/ontology store update (streamed chat tokens, file lists,
  // ontology loads), which made section switches pay for a full dock render.
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const activePanelSection = useWorkspaceStore((s) => s.activePanelSection);
  const setActivePanelSection = useWorkspaceStore((s) => s.setActivePanelSection);
  // What the column should show, updated on click before React paints it.
  // The store lags by a frame so a second click is not read against the old section.
  const intendedPanelRef = useRef<SidebarSection | null>(activePanelSection);
  const sidebarNavOrder = useWorkspaceStore((s) => s.sidebarNavOrder);
  const setSidebarNavOrder = useWorkspaceStore((s) => s.setSidebarNavOrder);
  const dockWidth = useWorkspaceStore((s) => s.dockWidth);
  const setDockWidth = useWorkspaceStore((s) => s.setDockWidth);
  // A tablet's dock is compact (#2101): icons only, its width fixed, its lower items in More.
  const tablet = useIsTabletShell();

  const fetchFiles = useFilesStore((s) => s.fetchFiles);

  // The dock's list, and Settings pinned under it: from the navigation's registry.
  const features = useFeatures();
  // What needs looking at, on its item (Orchestrations: failed runs not seen yet).
  const railBadges = useRailBadges();
  const settingsHref = useSettingsHref();
  const featureEntryPath = useFeatureEntryPath();

  useEffect(() => {
    setMounted(true);
  }, []);

  useEffect(() => () => {
    if (holdTimerRef.current) clearTimeout(holdTimerRef.current);
    if (panelTimerRef.current) clearTimeout(panelTimerRef.current);
    document.body.style.cursor = '';
    document.body.style.userSelect = '';
  }, []);

  // Closing is cheap and should happen inside the click. Opening a column
  // renders that section, so it waits until the click has painted — and it
  // does not wait for the page route, which is a compile round-trip in dev.
  const showPanel = (id: SidebarSection | null) => {
    intendedPanelRef.current = id;
    if (panelTimerRef.current) clearTimeout(panelTimerRef.current);
    panelTimerRef.current = null;
    if (id === null) {
      setActivePanelSection(null);
      return;
    }
    panelTimerRef.current = setTimeout(() => {
      panelTimerRef.current = null;
      setActivePanelSection(id);
    }, 0);
  };

  // Route commits catch up with the column. A click that already chose a
  // different section wins over a navigation that left earlier.
  const applyPanelFromRoute = (id: SidebarSection | null) => {
    if (intendedPanelRef.current && id && intendedPanelRef.current !== id) return;
    if (panelTimerRef.current) {
      clearTimeout(panelTimerRef.current);
      panelTimerRef.current = null;
    }
    intendedPanelRef.current = id;
    setActivePanelSection(id);
  };

  // Other entry points (Home, quick open, the top bar) write the store
  // directly. Follow them unless a click is already queued ahead of the store.
  useEffect(() => {
    if (panelTimerRef.current) return;
    intendedPanelRef.current = activePanelSection;
  }, [activePanelSection]);

  const urlSection = useMemo(() => {
    return NAV_FEATURES.find((s) => isNavFeaturePath(s, pathname, currentWorkspaceId)) ?? null;
  }, [pathname, currentWorkspaceId]);

  useEffect(() => {
    if (urlSection?.id === 'files' && features.files) { fetchFiles(); }
    // Ontology reads its own lists (the dictionary, the ontology files): nothing to fetch here.
  }, [urlSection?.id, currentWorkspaceId, features.files, fetchFiles]);

  useEffect(() => {
    setPendingSection(null);
  }, [pathname]);

  const lastReconciledPathRef = useRef<string | null>(null);
  useEffect(() => {
    const previousPath = lastReconciledPathRef.current;
    if (previousPath === pathname) return;
    lastReconciledPathRef.current = pathname;
    const ws = useWorkspaceStore.getState();
    if (ws.keepPanelClosedOnNextRoute) {
      ws.setKeepPanelClosedOnNextRoute(false);
    }
    const next = panelFromPathChange({
      previousPath,
      pathname,
      urlSection: urlSection?.id ?? null,
      keepPanelClosed: ws.keepPanelClosedOnNextRoute,
      currentPanel: ws.activePanelSection,
      lastPanel: ws.lastActivePanelSection,
    });
    // Tablet (#2101): the column is a drawer, closed by any navigation the dock did not start
    // (its click marked the path it left), and on a first load.
    if (isTabletShell(readViewport()) && pendingSection?.from !== previousPath) {
      if (ws.activePanelSection !== null) applyPanelFromRoute(null);
      return;
    }
    if (next === 'keep') return;
    // While the chat pane holds the column closed, the page's column waits for the pane.
    if (next !== null && ws.deferPanelToPane(next)) return;
    // On first load the column held is the stored one: no click to defer to.
    if (previousPath === null) intendedPanelRef.current = null;
    applyPanelFromRoute(next);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pathname, urlSection]);

  // Pending until the pathname moves off the one the click started from.
  const pendingId = pendingSection && pendingSection.from === pathname ? pendingSection.id : null;

  const isSectionActive = (section: NavFeature) => {
    return pendingId ? pendingId === section.id : urlSection?.id === section.id;
  };

  const orderedSections = useMemo(() => {
    const order = mergeNavOrder(sidebarNavOrder, DEFAULT_NAV_ORDER);
    const index = new Map<string, number>(order.map((id, i) => [id, i]));
    return navEntries('dock', features)
      .sort((a, b) => (index.get(a.id) ?? 999) - (index.get(b.id) ?? 999));
  }, [sidebarNavOrder, features]);

  const dockLayout = layoutDockNav(
    navMeasure?.available ?? Number.POSITIVE_INFINITY,
    orderedSections.length,
    navMeasure?.item ?? 40,
    navMeasure?.padding ?? 24,
    tablet ? TABLET_DOCK_ITEMS : undefined,
  );
  const visibleSections = dockLayout.scroll
    ? orderedSections
    : orderedSections.slice(0, dockLayout.visibleCount);
  const overflowSections = dockLayout.scroll
    ? []
    : orderedSections.slice(dockLayout.visibleCount);

  // A section's top: where a new tab opens it, and where clicking it again goes back to.
  const getHomePath = useCallback((sectionId: SidebarSection): string | undefined => {
    if (sectionId === 'settings') return settingsHref;
    const entry = navFeature(sectionId);
    return entry ? navHomePath(entry, currentWorkspaceId) : getWorkspacePath(currentWorkspaceId, '/home');
  }, [currentWorkspaceId, settingsHref]);

  // Where a click opens a section: the feature's last page in this tab, else its top.
  const getDefaultPath = useCallback((sectionId: SidebarSection): string | undefined => {
    const home = getHomePath(sectionId);
    return home && sectionId !== 'settings' ? featureEntryPath(home) : home;
  }, [getHomePath, featureEntryPath]);

  // At mount, each section's code: its top route (stable) and its panel. Not the route
  // remembered in this tab, which moves as the user works in a feature and would be stale by
  // the click: hover, focus and click prefetch that exact route, with its list data.
  useEffect(() => {
    if (!currentWorkspaceId) return;
    for (const section of orderedSections) {
      const path = getHomePath(section.id);
      if (path) router.prefetch(path);
      prefetchSectionPanel(section.id);
    }
  }, [currentWorkspaceId, getHomePath, orderedSections, router]);

  // A section's list data, warmed when the pointer rests on its item (a pointer crossing
  // the rail warms nothing), when it is focused or clicked; never for a feature the caller
  // may not open.
  const [hoverIntent] = useState(createHoverIntent);
  useEffect(() => () => hoverIntent.leave(), [hoverIntent]);
  const warmSection = (section: NavFeature) =>
    prefetchSectionData(section.id, currentWorkspaceId, isNavFeatureOn(section, features));
  const prefetchRoute = (section: NavFeature) => {
    const path = getDefaultPath(section.id);
    if (path) router.prefetch(path);
    prefetchSectionPanel(section.id);
  };

  const handleSectionClick = (section: NavFeature) => {
    setHoverTip(null);
    // The list read starts with the click, alongside the route's code.
    hoverIntent.leave();
    warmSection(section);
    const path = getDefaultPath(section.id);
    const home = getHomePath(section.id);
    const navigates = !!path && path.split('?')[0] !== pathname;
    // The column changes with the page: a person who stays on theirs keeps its column.
    const navigate = (column?: () => void) => {
      if (!path) return;
      mayLeave(() => {
        column?.();
        setPendingSection({ id: section.id, from: pathname });
        router.push(path);
      });
    };
    const shown = intendedPanelRef.current;
    // Query-only change (e.g. a feature's remembered route): the pathname stays
    // put, so the reconciler will not run; switch the column here.
    const pushQueryOnly = () => {
      if (path && path !== pathname + window.location.search) router.push(path);
    };
    if (section.id === 'home') {
      // Closing is cheap, and the reconciler keeps a Workspaces panel open on
      // Home, so an explicit Home click still closes whatever column is open.
      if (navigates) navigate(() => showPanel(null));
      else showPanel(null);
      return;
    }
    if (section.id === 'settings') {
      // A full-screen shell of its own: the workspace's column stays as it was for the way back.
      if (navigates) navigate();
      return;
    }
    if (shown === section.id) {
      // Orchestrations away from its dashboard (a tab, a job, a run): back to the dashboard
      // (Overview), the panel kept open on it, not closed.
      if (section.id === 'orchestrations' && home && awayFromDashboard(pathname, window.location.search, home)) {
        router.push(dashboardHref(home, window.location.search));
        return;
      }
      // In an item of Slides, Documents or Sheets: back to its "All …" gallery, the panel kept.
      if (section.id === 'slides' || section.id === 'documents' || section.id === 'sheets') {
        const gallery = home;
        // An item, or its preview on the gallery (`?open=`): back to "All …".
        const previewing = new URLSearchParams(window.location.search).has('open');
        if (gallery && (isOfficeNestedPath(pathname, gallery) || (previewing && pathname === gallery))) {
          router.push(gallery);
          return;
        }
      }
      showPanel(null);
      return;
    }
    prefetchSectionPanel(section.id);
    if (navigates) {
      // The column used to open only after the route committed, so the dock
      // highlight moved and the list sat still for the whole page load.
      navigate(() => showPanel(section.id));
      return;
    }
    // Same route (column was closed): no pathname change, so open it now.
    showPanel(section.id);
    pushQueryOnly();
  };

  const measureDropIndex = useCallback((clientY: number) => {
    const drag = itemDragRef.current;
    if (drag?.origins.length) {
      return insertIndexFromPoint(drag.origins, drag.sizes, clientY);
    }
    const root = navRef.current;
    if (!root) return null;
    const nodes = Array.from(root.querySelectorAll<HTMLElement>('[data-nav-id]'));
    if (nodes.length === 0) return null;
    const origins = nodes.map((el) => el.getBoundingClientRect().top);
    const sizes = nodes.map((el) => el.getBoundingClientRect().height);
    return insertIndexFromPoint(origins, sizes, clientY);
  }, []);

  const placeGhost = (x: number, y: number, scale = 1.12) => {
    const el = ghostRef.current;
    if (!el) return;
    el.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
  };

  useLayoutEffect(() => {
    const drag = itemDragRef.current;
    if (!draggingId || !drag) return;
    placeGhost(
      drag.originLeft + (drag.lastX - drag.startX),
      drag.originTop + (drag.lastY - drag.startY),
    );
  }, [draggingId]);

  const setDrop = (next: number | null) => {
    dropIndexRef.current = next;
    setDropIndex(next);
  };

  const endDragChrome = () => {
    document.body.style.cursor = '';
    document.body.style.userSelect = '';
    setPressedId(null);
    setDraggingId(null);
    setDrop(null);
  };

  const liftItem = (clientX: number, clientY: number) => {
    const drag = itemDragRef.current;
    if (!drag || drag.lifted) return;
    drag.lifted = true;
    drag.lastX = clientX;
    drag.lastY = clientY;
    didDragRef.current = true;
    setHoverTip(null);
    document.body.style.cursor = 'grabbing';
    document.body.style.userSelect = 'none';
    setPressedId(null);
    setDraggingId(drag.id);
    setDrop(measureDropIndex(clientY) ?? drag.fromIndex);
  };

  const commitItemDrag = useCallback((id: SidebarSection, insertIndex: number) => {
    const visibleIds = visibleSections.map((s) => s.id);
    const nextVisible = moveNavItem(visibleIds, id, insertIndex);
    const full = [...nextVisible, ...overflowSections.map((s) => s.id)];
    setSidebarNavOrder(mergeNavOrder(full, mergeNavOrder(sidebarNavOrder, DEFAULT_NAV_ORDER)));
  }, [overflowSections, setSidebarNavOrder, sidebarNavOrder, visibleSections]);

  // A modified or middle press is the browser's: the link opens in a new tab or window (#2063).
  const opensElsewhere = (e: { button: number; metaKey: boolean; ctrlKey: boolean; shiftKey: boolean }) =>
    e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey;

  const onItemPointerDown = (section: NavFeature, e: React.PointerEvent<HTMLElement>) => {
    if (opensElsewhere(e)) return;
    e.preventDefault();
    const btn = e.currentTarget;
    const rect = btn.getBoundingClientRect();
    const root = navRef.current;
    const nodes = root ? Array.from(root.querySelectorAll<HTMLElement>('[data-nav-id]')) : [];
    const origins = nodes.map((el) => el.getBoundingClientRect().top);
    const sizes = nodes.map((el) => el.getBoundingClientRect().height);
    const fromIndex = visibleSections.findIndex((s) => s.id === section.id);
    const slot = origins.length > 1 ? origins[1] - origins[0] : rect.height + 4;
    itemDragRef.current = {
      id: section.id,
      fromIndex,
      startX: e.clientX,
      startY: e.clientY,
      originLeft: rect.left,
      originTop: rect.top,
      width: rect.width,
      height: rect.height,
      slot,
      origins,
      sizes,
      pointerId: e.pointerId,
      lifted: false,
      lastX: e.clientX,
      lastY: e.clientY,
    };
    didDragRef.current = false;
    setPressedId(section.id);
    btn.setPointerCapture(e.pointerId);
    if (holdTimerRef.current) clearTimeout(holdTimerRef.current);
    holdTimerRef.current = setTimeout(() => {
      const live = itemDragRef.current;
      if (!live) return;
      liftItem(live.lastX, live.lastY);
    }, LIFT_HOLD_MS);
  };

  const onItemPointerMove = (e: React.PointerEvent<HTMLElement>) => {
    const drag = itemDragRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;
    drag.lastX = e.clientX;
    drag.lastY = e.clientY;
    const dist = Math.hypot(e.clientX - drag.startX, e.clientY - drag.startY);
    if (!drag.lifted) {
      if (dist < dragThresholdPx()) return;
      if (holdTimerRef.current) {
        clearTimeout(holdTimerRef.current);
        holdTimerRef.current = null;
      }
      liftItem(e.clientX, e.clientY);
    }
    placeGhost(
      drag.originLeft + (e.clientX - drag.startX),
      drag.originTop + (e.clientY - drag.startY),
    );
    const next = measureDropIndex(e.clientY);
    if (next != null && next !== dropIndexRef.current) setDrop(next);
  };

  const onItemPointerUp = (section: NavFeature, _e: React.PointerEvent<HTMLElement>) => {
    if (holdTimerRef.current) {
      clearTimeout(holdTimerRef.current);
      holdTimerRef.current = null;
    }
    const drag = itemDragRef.current;
    itemDragRef.current = null;
    // No press of ours began (a middle or modified press, the browser's): nothing to do.
    if (!drag) return;
    const lifted = drag.lifted;
    const insertIndex = dropIndexRef.current;
    endDragChrome();
    if (lifted) {
      if (drag && insertIndex != null) commitItemDrag(drag.id, insertIndex);
      return;
    }
    handleSectionClick(section);
  };

  const onItemPointerCancel = () => {
    if (holdTimerRef.current) {
      clearTimeout(holdTimerRef.current);
      holdTimerRef.current = null;
    }
    itemDragRef.current = null;
    endDragChrome();
  };

  const placeMoreMenu = () => {
    const btn = moreBtnRef.current;
    if (!btn) return;
    const rect = btn.getBoundingClientRect();
    const margin = 8;
    const spaceBelow = window.innerHeight - rect.top - margin;
    const spaceAbove = rect.bottom - margin;
    const openUp = spaceBelow < 240 && spaceAbove > spaceBelow;
    const maxHeight = Math.max(160, Math.min(384, openUp ? spaceAbove : spaceBelow));
    setMorePos({
      top: openUp ? Math.max(margin, rect.bottom - maxHeight) : Math.max(margin, rect.top),
      start: Math.min(pastInlineEnd(btn, margin, rect), window.innerWidth - 232),
      maxHeight,
    });
  };

  useEffect(() => {
    if (!dockLayout.overflow) setMoreOpen(false);
  }, [dockLayout.overflow]);

  useEffect(() => {
    if (!moreOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMoreOpen(false);
    };
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as Node;
      if (moreBtnRef.current?.contains(target) || moreMenuRef.current?.contains(target)) return;
      setMoreOpen(false);
    };
    const onReposition = () => placeMoreMenu();
    window.addEventListener('keydown', onKey);
    document.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('resize', onReposition);
    return () => {
      window.removeEventListener('keydown', onKey);
      document.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('resize', onReposition);
    };
  }, [moreOpen, overflowSections.length]);

  const labeled = !tablet && dockShowsLabels(dockWidth);
  const { isDragging: isResizing, handleDragStart } = useColumnResize(dockWidth, setDockWidth);

  useLayoutEffect(() => {
    const nav = navRef.current;
    if (!nav) return;
    const measure = () => {
      if (itemDragRef.current?.lifted) return;
      const cs = getComputedStyle(nav);
      const padding = Math.round((parseFloat(cs.paddingTop) || 0) + (parseFloat(cs.paddingBottom) || 0));
      const sample = nav.querySelector<HTMLElement>('[data-nav-id], [data-dock-more]');
      const item = Math.ceil(sample?.getBoundingClientRect().height || 40);
      const available = Math.floor(nav.clientHeight);
      setNavMeasure((prev) => {
        if (prev && prev.available === available && prev.item === item && prev.padding === padding) return prev;
        return { available, item, padding };
      });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(nav);
    return () => observer.disconnect();
  }, [labeled, orderedSections.length]);

  // Collapsed dock has no room for labels, so a hover flyout carries the
  // section title + description instead of relying on the native title tooltip.
  const showTip = (tip: { id: string; label: string; description: string }, el: HTMLElement) => {
    if (labeled || draggingId) return;
    const rect = el.getBoundingClientRect();
    setHoverTip({ ...tip, top: rect.top + rect.height / 2, start: pastInlineEnd(el, 10, rect) });
  };
  const showHoverTip = (section: NavFeature, el: HTMLElement) =>
    showTip({ id: section.id, label: navText.label(section.id), description: navText.description(section.id) }, el);
  const hideHoverTip = () => setHoverTip(null);

  const draggingSection = draggingId
    ? orderedSections.find((s) => s.id === draggingId)
    : undefined;
  const dragMetrics = draggingId ? itemDragRef.current : null;

  return (
    <>
      {isResizing && <div className="fixed inset-0 z-50 cursor-col-resize" />}
      <aside
        className={cn(
          'glass flex h-full flex-col border-e border-border/50 flex-shrink-0 select-none',
          !isResizing && 'transition-[width] duration-300',
        )}
        style={{ width: tablet ? DOCK_WIDTH_MIN : dockWidth }}
        aria-label={t('label')}
      >
      <WorkspaceSwitcher />

      <nav
        ref={navRef}
        className={cn(
          'flex min-h-0 flex-1 flex-col py-3',
          // overflow-x-hidden matters: `overflow-y: auto` forces overflow-x to
          // compute to `auto` too, and at DOCK_WIDTH_MIN the vertical
          // scrollbar leaves the 40px buttons + px-2 8px short, enough to
          // raise a horizontal scrollbar across the foot of the dock.
          draggingId
            ? 'overflow-visible'
            : dockLayout.scroll
              ? 'overflow-y-auto overflow-x-hidden scrollbar-none'
              : 'overflow-y-hidden overflow-x-hidden',
          labeled ? 'px-2' : 'items-center px-2'
        )}
        style={{ gap: dockLayout.gap }}
      >
        {visibleSections.map((section, index) => {
          const active = isSectionActive(section);
          const isDragging = draggingId === section.id;
          const isPressed = pressedId === section.id && !isDragging;
          const fromIndex = itemDragRef.current?.fromIndex ?? -1;
          const slot = itemDragRef.current?.slot ?? 0;
          const shift = draggingId && dropIndex != null && fromIndex >= 0
            ? shiftForReorder(index, fromIndex, dropIndex) * slot
            : 0;
          return (
            // A link (#2063): its URL on hover, Cmd/Ctrl-click and a middle click open it in a new
            // tab. A plain press navigates on pointer up (the rail's own logic, and dragging to
            // reorder), so its click does not load the page; Enter (a click no pointer began) does.
            <a
              key={section.id}
              data-nav-id={section.id}
              href={getDefaultPath(section.id) ?? '#'}
              draggable={false}
              onPointerDown={(e) => onItemPointerDown(section, e)}
              onPointerMove={onItemPointerMove}
              onPointerUp={(e) => onItemPointerUp(section, e)}
              onPointerCancel={onItemPointerCancel}
              onPointerEnter={(e) => {
                prefetchRoute(section);
                hoverIntent.enter(section.id, () => warmSection(section));
                showHoverTip(section, e.currentTarget);
              }}
              onPointerLeave={() => {
                hoverIntent.leave();
                hideHoverTip();
              }}
              onFocus={(e) => {
                prefetchRoute(section);
                warmSection(section);
                showHoverTip(section, e.currentTarget);
              }}
              onBlur={hideHoverTip}
              onClick={(e) => {
                if (didDragRef.current) {
                  e.preventDefault();
                  e.stopPropagation();
                  didDragRef.current = false;
                  return;
                }
                if (opensElsewhere(e)) return;
                e.preventDefault();
                if (e.detail === 0) handleSectionClick(section);
              }}
              aria-label={railLabel(navText.label(section.id), railBadges[section.id])}
              className={cn(
                'relative flex flex-shrink-0 items-center rounded-lg touch-none outline-none focus-visible:ring-0',
                'hover:bg-workspace-accent-10 hover:text-workspace-accent',
                active ? 'bg-workspace-accent-15 text-workspace-accent' : 'text-muted-foreground',
                labeled ? 'w-full gap-3 py-2 ps-3 pe-4' : 'h-10 w-10 justify-center',
                isDragging ? 'cursor-grabbing' : 'cursor-grab',
              )}
              style={{
                transform: isPressed
                  ? 'scale(0.92)'
                  : isDragging
                    ? undefined
                    : shift
                      ? translateY(shift)
                      : undefined,
                transition: isDragging ? 'none' : ITEM_TRANSITION,
                visibility: isDragging ? 'hidden' : 'visible',
                zIndex: isPressed ? 1 : undefined,
              }}
            >
              <span className="flex-shrink-0 pointer-events-none"><section.icon size={18} /></span>
              {labeled && <span className="truncate text-sm font-medium pointer-events-none">{navText.label(section.id)}</span>}
              <RailBadgeMark badge={railBadges[section.id]} labeled={labeled} />
            </a>
          );
        })}
        {overflowSections.length > 0 && (
          <button
            ref={moreBtnRef}
            type="button"
            data-dock-more=""
            data-testid="dock-more"
            aria-label={overflowSections.some((s) => railBadges[s.id]) ? t('moreNeedsLooking') : tc('more')}
            aria-haspopup="menu"
            aria-expanded={moreOpen}
            onClick={() => {
              setHoverTip(null);
              if (moreOpen) {
                setMoreOpen(false);
                return;
              }
              placeMoreMenu();
              setMoreOpen(true);
            }}
            onPointerEnter={(e) => showTip(
              { id: 'dock-more', label: tc('more'), description: t('moreDescription') },
              e.currentTarget,
            )}
            onPointerLeave={hideHoverTip}
            className={cn(
              'relative flex flex-shrink-0 items-center rounded-lg outline-none focus-visible:ring-0',
              'hover:bg-workspace-accent-10 hover:text-workspace-accent',
              moreOpen || overflowSections.some((section) => isSectionActive(section))
                ? 'bg-workspace-accent-15 text-workspace-accent'
                : 'text-muted-foreground',
              labeled ? 'w-full gap-3 py-2 ps-3 pe-4' : 'h-10 w-10 justify-center',
            )}
          >
            <MoreHorizontal size={18} className="flex-shrink-0" />
            {labeled && <span className="truncate text-sm font-medium">{tc('more')}</span>}
            {overflowSections.some((s) => railBadges[s.id]) && (
              <span
                aria-hidden="true"
                data-rail-badge=""
                className={cn(
                  'pointer-events-none h-2 w-2 rounded-full bg-destructive',
                  labeled ? 'ms-auto' : 'absolute end-1 top-1',
                )}
              />
            )}
          </button>
        )}
      </nav>

      {/*
        Pinned below the main list so Settings stays in view.
        Same column of destinations: no divider, no top padding of its own.
      */}
      <nav
        className={cn(
          'flex flex-shrink-0 flex-col gap-1 pb-3',
          labeled ? 'px-2' : 'items-center px-2'
        )}
      >
        {navEntries('dock-bottom', features).map((section) => {
          const active = isSectionActive(section);
          return (
            <a
              key={section.id}
              href={getDefaultPath(section.id) ?? '#'}
              onClick={(e) => {
                // Cmd/Ctrl-click, a middle click: the browser opens it in a new tab (#2063).
                if (opensElsewhere(e)) return;
                e.preventDefault();
                handleSectionClick(section);
              }}
              onPointerEnter={(e) => {
                prefetchSectionPanel(section.id);
                const path = getDefaultPath(section.id);
                if (path) router.prefetch(path);
                showHoverTip(section, e.currentTarget);
              }}
              onPointerLeave={hideHoverTip}
              onFocus={(e) => showHoverTip(section, e.currentTarget)}
              onBlur={hideHoverTip}
              aria-label={navText.label(section.id)}
              className={cn(
                'flex flex-shrink-0 items-center rounded-lg transition-all outline-none focus-visible:ring-0',
                'hover:bg-workspace-accent-10 hover:text-workspace-accent',
                active ? 'bg-workspace-accent-15 text-workspace-accent' : 'text-muted-foreground',
                labeled ? 'w-full gap-3 py-2 ps-3 pe-4' : 'h-10 w-10 justify-center'
              )}
            >
              <span className="flex-shrink-0"><section.icon size={18} /></span>
              {labeled && <span className="truncate text-sm font-medium">{navText.label(section.id)}</span>}
            </a>
          );
        })}
      </nav>

      {/* The avatar reads as its own thing without a rule drawn over it. */}
      <div
        className={cn(
          'flex flex-shrink-0 flex-col pb-2',
          labeled ? 'px-2' : 'items-center px-2',
        )}
      >
        <DockProfile labeled={labeled} />
      </div>

      {draggingSection && dragMetrics && mounted && createPortal(
        <div
          ref={ghostRef}
          className={cn(
            'pointer-events-none fixed left-0 top-0 z-[500] flex items-center rounded-none',
            'bg-background text-workspace-accent',
            'shadow-[0_16px_40px_rgba(0,0,0,0.28)] ring-0',
            labeled ? 'gap-3 px-3' : 'justify-center',
          )}
          style={{
            width: dragMetrics.width,
            height: dragMetrics.height,
            transform: `translate(${dragMetrics.originLeft}px, ${dragMetrics.originTop}px) scale(1.12)`,
            transformOrigin: 'center center',
            willChange: 'transform',
          }}
        >
          <span className="flex-shrink-0"><draggingSection.icon size={18} /></span>
          {labeled && <span className="truncate text-sm font-medium">{navText.label(draggingSection.id)}</span>}
        </div>,
        document.body,
      )}

      {moreOpen && mounted && morePos && overflowSections.length > 0 && createPortal(
        <div
          ref={moreMenuRef}
          role="menu"
          aria-label={t('moreSections')}
          data-testid="dock-more-menu"
          className="fixed z-[500] w-56 overflow-y-auto border border-border bg-background py-1 shadow-lg"
          style={{ top: morePos.top, insetInlineStart: morePos.start, maxHeight: morePos.maxHeight }}
        >
          {overflowSections.map((section) => {
            const active = isSectionActive(section);
            return (
              <button
                key={section.id}
                type="button"
                role="menuitem"
                onPointerEnter={() => {
                  prefetchRoute(section);
                  hoverIntent.enter(section.id, () => warmSection(section));
                }}
                onPointerLeave={() => hoverIntent.leave()}
                onClick={() => {
                  setMoreOpen(false);
                  handleSectionClick(section);
                }}
                className={cn(
                  'flex w-full items-center gap-3 px-3 py-2 text-start outline-none',
                  'hover:bg-workspace-accent-10 hover:text-workspace-accent',
                  active ? 'bg-workspace-accent-15 text-workspace-accent' : 'text-foreground',
                )}
              >
                <span className="flex-shrink-0"><section.icon size={18} /></span>
                <span className="min-w-0">
                  <span className="block truncate text-sm font-medium">{navText.label(section.id)}</span>
                  <span className="block truncate text-xs text-muted-foreground">{navText.description(section.id)}</span>
                </span>
                <RailBadgeMark badge={railBadges[section.id]} labeled />
              </button>
            );
          })}
        </div>,
        document.body,
      )}

      {hoverTip && mounted && createPortal(
        <div
          role="tooltip"
          className="pointer-events-none fixed z-[500] w-56 -translate-y-1/2 border border-border bg-background px-3 py-2 shadow-lg"
          style={{ top: hoverTip.top, insetInlineStart: hoverTip.start }}
        >
          <p className="text-sm font-medium text-foreground">{hoverTip.label}</p>
          <p className="mt-0.5 text-xs text-muted-foreground">{hoverTip.description}</p>
        </div>,
        document.body,
      )}
    </aside>
      {!tablet && (
        <ColumnResizeHandle onMouseDown={handleDragStart} label={t('resize')} isActive={isResizing} />
      )}
    </>
  );
}
