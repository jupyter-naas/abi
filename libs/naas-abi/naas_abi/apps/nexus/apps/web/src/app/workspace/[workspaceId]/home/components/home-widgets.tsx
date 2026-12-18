'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react';
import { MoreHorizontal, Pencil, Minus, Plus } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { toast } from '@/components/ui/toast';
import type { FeatureKey } from '@/lib/feature-access';
import {
  DESK_GAP,
  DESK_PITCH,
  HOME_WIDGET_SIZES,
  MAX_HOME_WIDGETS,
  addWidget,
  availableWidgetKinds,
  canDropWidget,
  deskCells,
  dropWidget,
  fetchHomeWidgets,
  placeIcons,
  placeWidgets,
  removeWidget,
  saveHomeWidgets,
  updateWidget,
  visibleWidgets,
  widgetKind,
  widgetSpan,
  type HomeWidget,
  type HomeWidgetConfig,
  type HomeWidgetSize,
  type PlacedWidget,
} from '@/lib/home-widgets';
import { cn } from '@/lib/utils';
import { HomeWidgetConfigDialog } from './home-widget-config-dialog';
import { HomeWidgetView, type HomeWidgetData } from './home-widget-views';

const SIZE_NAME: Record<HomeWidgetSize, string> = { small: 'Small', medium: 'Medium', large: 'Large' };
const SIZE_LETTER: Record<HomeWidgetSize, string> = { small: 'S', medium: 'M', large: 'L' };
/** Phone: two columns, a small widget one cell, a medium or large one the row. */
const MOBILE_SIZE_CLASS: Record<HomeWidgetSize, string> = {
  small: 'col-span-1 row-span-1',
  medium: 'col-span-2 row-span-1',
  large: 'col-span-2 row-span-2',
};
/** The desk's padding (Tailwind p-8), where the grid starts. */
const DESK_PADDING = 32;
/** A press that moves less than this is a click, not a drag. */
const DRAG_THRESHOLD = 5;

const cardClass = 'group/widget relative min-w-0 overflow-hidden bg-black/40 p-3 text-white shadow-lg backdrop-blur-md';

export interface DeskIcon {
  key: string;
  node: ReactNode;
}

interface Press {
  id: string;
  pointerId: number;
  startX: number;
  startY: number;
  /** Pointer offset inside the card, in px. */
  dx: number;
  dy: number;
}

interface Drag {
  id: string;
  left: number;
  top: number;
}

/**
 * The Home desk (#2078): the icons and the widgets on one grid over the wallpaper. An
 * icon takes a cell, a widget a block of cells; widgets never overlap, and the icons fill
 * the cells they leave, row by row. Members see the widgets; owners and admins
 * (`canEdit`) drag a widget to free cells, and from its ⋯ menu (or a right click) edit
 * its content, resize it or remove it, each saved at once. Home › Edit › Edit widgets…
 * opens the gallery to add widgets; there, changes wait for Done. On a phone the
 * widgets stack above the icons.
 */
export function HomeWidgets({
  workspaceId,
  canEdit,
  editing,
  onEditingChange,
  canUse,
  isMobile,
  data,
  icons,
}: {
  workspaceId: string;
  canEdit: boolean;
  editing: boolean;
  onEditingChange: (editing: boolean) => void;
  canUse: (feature: FeatureKey) => boolean;
  isMobile: boolean;
  data: Omit<HomeWidgetData, 'interactive'>;
  /** The desk's icons (Chat, Files, apps, starred), placed around the widgets. */
  icons: DeskIcon[];
}) {
  const [saved, setSaved] = useState<HomeWidget[]>([]);
  const [draft, setDraft] = useState<HomeWidget[]>([]);
  const [saving, setSaving] = useState(false);
  const [configuring, setConfiguring] = useState<string | null>(null);
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [columns, setColumns] = useState(10);
  const layer = useRef<HTMLDivElement>(null);
  const press = useRef<Press | null>(null);
  const dragged = useRef(false);

  useEffect(() => {
    let cancelled = false;
    setSaved([]);
    fetchHomeWidgets(workspaceId)
      .then((widgets) => {
        if (!cancelled) setSaved(widgets);
      })
      .catch(() => {
        // Widgets are decoration: the desk stays as it is.
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  // Entering the edit mode starts from what is saved.
  useEffect(() => {
    if (editing) setDraft(saved);
    setDrag(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editing]);

  // How many cells the desk is wide, as it is resized.
  useEffect(() => {
    const element = layer.current;
    if (!element || isMobile) return;
    const measure = () => setColumns(deskCells(element.clientWidth - 2 * DESK_PADDING));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [isMobile]);

  const current = editing ? draft : saved;
  const kinds = useMemo(() => availableWidgetKinds(canUse), [canUse]);
  const shown = useMemo(() => visibleWidgets(current, canUse), [current, canUse]);
  const placed = useMemo(() => placeWidgets(shown, columns), [shown, columns]);
  const iconCells = useMemo(() => placeIcons(icons.length, placed, columns), [icons.length, placed, columns]);
  const configured = configuring ? current.find((widget) => widget.id === configuring) ?? null : null;

  /** Every widget with the cell it shows, so the desk stays as arranged once saved. */
  const withCells = useCallback(
    (widgets: HomeWidget[]) => {
      if (isMobile) return widgets;
      const cells = new Map(placeWidgets(widgets, columns).map((w) => [w.id, w]));
      return widgets.map((w) => cells.get(w.id) ?? w);
    },
    [columns, isMobile],
  );

  /** Outside the edit mode a change is saved at once (and undone if the save fails). */
  const persist = useCallback(
    async (next: HomeWidget[]) => {
      const before = saved;
      const layout = withCells(next);
      setSaved(layout);
      try {
        setSaved(await saveHomeWidgets(workspaceId, layout));
      } catch (error) {
        setSaved(before);
        toast({ tone: 'error', title: 'Widget not saved', detail: error instanceof Error ? error.message : undefined });
      }
    },
    [saved, withCells, workspaceId],
  );

  const apply = useCallback(
    (change: (widgets: HomeWidget[]) => HomeWidget[]) => {
      if (editing) setDraft((widgets) => change(widgets));
      else void persist(change(saved));
    },
    [editing, persist, saved],
  );

  const cancel = useCallback(() => {
    setConfiguring(null);
    onEditingChange(false);
  }, [onEditingChange]);

  const done = useCallback(async () => {
    setSaving(true);
    try {
      setSaved(await saveHomeWidgets(workspaceId, withCells(draft)));
      onEditingChange(false);
    } catch (error) {
      toast({ tone: 'error', title: 'Widgets not saved', detail: error instanceof Error ? error.message : undefined });
    } finally {
      setSaving(false);
    }
  }, [draft, onEditingChange, withCells, workspaceId]);

  const add = (type: HomeWidget['type']) => {
    const kind = kinds.find((k) => k.type === type);
    if (!kind) return;
    const next = addWidget(draft, kind);
    setDraft(next);
    if (kind.configurable && next.length > draft.length) setConfiguring(next[next.length - 1].id);
  };

  // --- Dragging (admins; a press that moves is a drag, else a click) -----------------

  const gridPoint = (event: PointerEvent) => {
    const element = layer.current!;
    const box = element.getBoundingClientRect();
    return {
      x: event.clientX - box.left + element.scrollLeft - DESK_PADDING,
      y: event.clientY - box.top + element.scrollTop - DESK_PADDING,
    };
  };

  const onPointerDown = (event: PointerEvent<HTMLDivElement>, widget: PlacedWidget) => {
    if (!canEdit || isMobile || event.button !== 0) return;
    if ((event.target as HTMLElement).closest('[data-widget-control]')) return;
    const point = gridPoint(event);
    press.current = {
      id: widget.id,
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      dx: point.x - widget.x * DESK_PITCH,
      dy: point.y - widget.y * DESK_PITCH,
    };
    dragged.current = false;
  };

  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const started = press.current;
    if (!started) return;
    if (!drag) {
      if (Math.hypot(event.clientX - started.startX, event.clientY - started.startY) < DRAG_THRESHOLD) return;
      event.currentTarget.setPointerCapture(started.pointerId);
      dragged.current = true;
      setMenuFor(null);
    }
    const point = gridPoint(event);
    setDrag({ id: started.id, left: point.x - started.dx, top: point.y - started.dy });
  };

  const target = drag ? { x: Math.round(drag.left / DESK_PITCH), y: Math.round(drag.top / DESK_PITCH) } : null;
  const targetOk = drag && target ? canDropWidget(current, drag.id, target.x, target.y, columns) : false;

  const onPointerUp = () => {
    if (drag && target && targetOk) {
      const { id } = drag;
      const { x, y } = target;
      apply((widgets) => dropWidget(widgets, id, x, y, columns));
    }
    press.current = null;
    setDrag(null);
  };

  const onKey = (event: KeyboardEvent<HTMLDivElement>, widget: PlacedWidget) => {
    if (!canEdit || !event.altKey) return;
    const step = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[event.key];
    if (!step) return;
    event.preventDefault();
    apply((widgets) => dropWidget(widgets, widget.id, widget.x + step[0], widget.y + step[1], columns));
  };

  // --- A widget's menu: edit, resize, remove ------------------------------------------

  const menuItems = (widget: HomeWidget): MenuEntry[] => [
    ...(widgetKind(widget.type)?.configurable
      ? [{ id: 'edit', label: 'Edit content…', onSelect: () => setConfiguring(widget.id) } as MenuEntry]
      : []),
    {
      kind: 'submenu',
      id: 'size',
      label: 'Size',
      value: SIZE_NAME[widget.size],
      items: HOME_WIDGET_SIZES.map((size) => ({
        id: size,
        label: SIZE_NAME[size],
        checked: widget.size === size,
        onSelect: () => apply((widgets) => updateWidget(widgets, widget.id, { size })),
      })),
    },
    { kind: 'separator', id: 'sep' },
    ...(editing ? [] : [{ id: 'add', label: 'Add widgets…', onSelect: () => onEditingChange(true) } as MenuEntry]),
    {
      id: 'remove',
      label: 'Remove widget',
      destructive: true,
      onSelect: () => apply((widgets) => removeWidget(widgets, widget.id)),
    },
  ];

  const controls = (widget: HomeWidget) =>
    canEdit ? (
      <div
        data-widget-control
        className={cn(
          'absolute right-1.5 top-1.5 z-10 transition-opacity',
          editing || menuFor === widget.id ? 'opacity-100' : 'opacity-0 focus-within:opacity-100 group-hover/widget:opacity-100',
        )}
      >
        <Menu
          open={menuFor === widget.id}
          onOpenChange={(open) => setMenuFor(open ? widget.id : null)}
          items={menuItems(widget)}
          align="end"
          testId={`home-widget-menu-${widget.id}`}
          trigger={
            <button
              type="button"
              aria-label={`${widgetKind(widget.type)?.label} options`}
              className="flex h-6 w-6 items-center justify-center rounded-full bg-neutral-900/70 text-white shadow hover:bg-neutral-800"
            >
              <MoreHorizontal size={14} />
            </button>
          }
        />
      </div>
    ) : null;

  const editBadges = (widget: HomeWidget) =>
    editing ? (
      <div data-widget-control>
        <button
          type="button"
          aria-label={`Remove ${widgetKind(widget.type)?.label}`}
          title="Remove"
          onClick={() => apply((widgets) => removeWidget(widgets, widget.id))}
          className="absolute left-1.5 top-1.5 z-10 flex h-5 w-5 items-center justify-center rounded-full bg-neutral-800/90 text-white shadow hover:bg-neutral-700"
        >
          <Minus size={12} />
        </button>
        <div className="absolute bottom-1.5 right-1.5 z-10 flex items-center gap-0.5 bg-neutral-900/80 p-0.5">
          {widgetKind(widget.type)?.configurable && (
            <button
              type="button"
              aria-label="Edit content"
              title="Edit content"
              onClick={() => setConfiguring(widget.id)}
              className="flex h-5 w-5 items-center justify-center text-white/80 hover:bg-white/15"
            >
              <Pencil size={11} />
            </button>
          )}
          {HOME_WIDGET_SIZES.map((size) => (
            <button
              key={size}
              type="button"
              aria-label={SIZE_NAME[size]}
              aria-pressed={widget.size === size}
              title={SIZE_NAME[size]}
              onClick={() => apply((widgets) => updateWidget(widgets, widget.id, { size }))}
              className={cn(
                'h-5 w-5 text-[10px] font-semibold',
                widget.size === size ? 'bg-white text-neutral-900' : 'text-white/80 hover:bg-white/15',
              )}
            >
              {SIZE_LETTER[size]}
            </button>
          ))}
        </div>
      </div>
    ) : null;

  const configDialog = (
    <HomeWidgetConfigDialog
      widget={configured}
      onClose={() => setConfiguring(null)}
      onSave={(config: HomeWidgetConfig) => {
        const id = configuring;
        setConfiguring(null);
        if (id) apply((widgets) => updateWidget(widgets, id, { config }));
      }}
    />
  );

  const gallery = editing ? (
    <section
      aria-label="Widget gallery"
      data-testid="home-widgets-gallery"
      className={cn(
        'bg-black/55 p-3 text-white shadow-2xl backdrop-blur-xl',
        isMobile ? 'mx-6 mt-4' : 'absolute bottom-6 left-1/2 z-30 w-[min(56rem,calc(100%-4rem))] -translate-x-1/2',
      )}
    >
      <div className="mb-2 flex items-center justify-between gap-3">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-white/60">Add a widget</span>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={cancel} disabled={saving}>
            Cancel
          </Button>
          <Button size="sm" onClick={() => void done()} disabled={saving} data-testid="home-widgets-done">
            {saving ? 'Saving…' : 'Done'}
          </Button>
        </div>
      </div>
      <ul className={cn('gap-1', isMobile ? 'space-y-1' : 'grid grid-cols-3')}>
        {kinds.map((kind) => (
          <li key={kind.type}>
            <button
              type="button"
              disabled={draft.length >= MAX_HOME_WIDGETS}
              data-testid={`home-widgets-gallery-${kind.type}`}
              onClick={() => add(kind.type)}
              className="flex w-full items-start gap-2 px-2 py-1.5 text-left hover:bg-white/10 disabled:opacity-50"
            >
              <Plus size={14} className="mt-0.5 shrink-0 text-white/70" />
              <span className="min-w-0">
                <span className="block text-[13px] font-medium">{kind.label}</span>
                <span className="block truncate text-[12px] text-white/65">{kind.description}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  ) : null;

  const addButton =
    canEdit && !editing && shown.length === 0 ? (
      <button
        type="button"
        onClick={() => onEditingChange(true)}
        className={cn(
          'flex items-center gap-1.5 bg-black/25 px-3 py-1.5 text-[12px] font-medium text-white/85 backdrop-blur-md hover:bg-black/40',
          isMobile ? 'mx-6 mt-4 self-end' : 'absolute bottom-8 right-8 z-20',
        )}
        data-testid="home-widgets-add"
      >
        <Plus size={13} /> Add widgets
      </button>
    ) : null;

  // Phone: the widgets stack in order above the icons.
  if (isMobile) {
    return (
      <div className="flex h-full w-full flex-col overflow-auto">
        {addButton}
        {shown.length > 0 && (
          <div data-testid="home-widgets" className="grid grid-flow-row-dense grid-cols-2 auto-rows-[9rem] gap-3 px-6 pt-6">
            {shown.map((widget) => (
              <div
                key={widget.id}
                data-testid={`home-widget-${widget.type}`}
                className={cn(cardClass, MOBILE_SIZE_CLASS[widget.size])}
              >
                <HomeWidgetView widget={widget} data={{ ...data, interactive: !editing }} />
                {editing ? editBadges(widget) : controls(widget)}
              </div>
            ))}
          </div>
        )}
        {gallery}
        <div className="flex content-start flex-wrap items-start gap-x-7 gap-y-8 p-8">
          {icons.map((icon) => (
            <div key={icon.key}>{icon.node}</div>
          ))}
        </div>
        {configDialog}
      </div>
    );
  }

  const bottom = Math.max(
    ...placed.map((w) => w.y + widgetSpan(w.size).h),
    ...iconCells.map((c) => c.y + 1),
    0,
  );
  const rows = bottom + (editing || drag ? 4 : 0);
  const draggedWidget = drag ? placed.find((w) => w.id === drag.id) : undefined;

  return (
    <>
      <div
        ref={layer}
        data-testid="home-desk"
        className={cn('absolute inset-0 overflow-auto p-8', editing && 'pb-56')}
      >
        <div className="relative" style={{ width: columns * DESK_PITCH - DESK_GAP, height: Math.max(0, rows * DESK_PITCH - DESK_GAP) }}>
          {icons.map((icon, index) => (
            <div
              key={icon.key}
              className="absolute flex justify-center transition-[left,top] duration-150"
              style={{
                left: iconCells[index].x * DESK_PITCH,
                top: iconCells[index].y * DESK_PITCH,
                width: DESK_PITCH - DESK_GAP,
              }}
            >
              {icon.node}
            </div>
          ))}
          {draggedWidget && target && (
            <div
              aria-hidden
              className={cn(
                'absolute border-2 border-dashed',
                targetOk ? 'border-white/80 bg-white/10' : 'border-red-400/80 bg-red-500/10',
              )}
              style={{
                left: target.x * DESK_PITCH,
                top: target.y * DESK_PITCH,
                width: widgetSpan(draggedWidget.size).w * DESK_PITCH - DESK_GAP,
                height: widgetSpan(draggedWidget.size).h * DESK_PITCH - DESK_GAP,
              }}
            />
          )}
          <div aria-label="Widgets" data-testid="home-widgets">
            {placed.map((widget) => {
              const { w, h } = widgetSpan(widget.size);
              const dragging = drag?.id === widget.id;
              return (
                <div
                  key={widget.id}
                  data-testid={`home-widget-${widget.type}`}
                  tabIndex={canEdit ? 0 : undefined}
                  onPointerDown={(event) => onPointerDown(event, widget)}
                  onPointerMove={onPointerMove}
                  onPointerUp={onPointerUp}
                  onPointerCancel={() => {
                    press.current = null;
                    setDrag(null);
                  }}
                  onClickCapture={(event) => {
                    // The click that ends a drag opens nothing.
                    if (dragged.current) {
                      event.preventDefault();
                      event.stopPropagation();
                      dragged.current = false;
                    }
                  }}
                  onContextMenu={(event) => {
                    if (!canEdit) return;
                    event.preventDefault();
                    setMenuFor(widget.id);
                  }}
                  onKeyDown={(event) => onKey(event, widget)}
                  aria-label={canEdit ? `${widgetKind(widget.type)?.label}: drag it, or Alt and the arrow keys` : undefined}
                  className={cn(
                    cardClass,
                    'absolute',
                    canEdit && 'touch-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-white/60',
                    editing && 'cursor-grab select-none outline-1 outline-white/30',
                    dragging && 'z-20 cursor-grabbing select-none opacity-90 shadow-2xl',
                    !dragging && 'transition-[left,top,width,height] duration-150',
                  )}
                  style={{
                    left: dragging ? drag.left : widget.x * DESK_PITCH,
                    top: dragging ? drag.top : widget.y * DESK_PITCH,
                    width: w * DESK_PITCH - DESK_GAP,
                    height: h * DESK_PITCH - DESK_GAP,
                  }}
                >
                  <HomeWidgetView widget={widget} data={{ ...data, interactive: !editing }} />
                  {editing ? editBadges(widget) : controls(widget)}
                </div>
              );
            })}
          </div>
        </div>
      </div>
      {addButton}
      {gallery}
      {configDialog}
    </>
  );
}
