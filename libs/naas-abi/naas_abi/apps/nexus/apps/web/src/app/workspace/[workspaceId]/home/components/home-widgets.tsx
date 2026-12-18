'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { Minus, Pencil, Plus } from 'lucide-react';
import { Button } from '@/components/ui/button';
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
  placeWidgets,
  removeWidget,
  saveHomeWidgets,
  updateWidget,
  visibleWidgets,
  widgetKind,
  widgetSpan,
  type HomeWidget,
  type HomeWidgetSize,
  type PlacedWidget,
} from '@/lib/home-widgets';
import { cn } from '@/lib/utils';
import { HomeWidgetConfigDialog } from './home-widget-config-dialog';
import { HomeWidgetView, type HomeWidgetData } from './home-widget-views';

const SIZE_CLASS: Record<HomeWidgetSize, string> = {
  small: 'col-span-1 row-span-1',
  medium: 'col-span-2 row-span-1',
  large: 'col-span-2 row-span-2',
};
const SIZE_LETTER: Record<HomeWidgetSize, string> = { small: 'S', medium: 'M', large: 'L' };
const SIZE_NAME: Record<HomeWidgetSize, string> = { small: 'Small', medium: 'Medium', large: 'Large' };
/** The desk's padding (Tailwind p-8), where the grid starts. */
const DESK_PADDING = 32;

const cardClass = 'relative min-w-0 overflow-hidden bg-black/40 p-3 text-white shadow-lg backdrop-blur-md';

interface Drag {
  id: string;
  /** Pointer offset inside the card when it was picked up. */
  dx: number;
  dy: number;
  /** Card's top-left, in grid pixels. */
  left: number;
  top: number;
}

/**
 * The widgets of the Home desk (#2078), frosted cards on a grid over the wallpaper.
 * Members see them; owners and admins (`canEdit`) open the edit mode from Home › Edit ›
 * Edit widgets…: drag a widget to any free cell (or Alt + arrows), remove, resize, add
 * from the gallery, then Done saves the layout with every widget's cell and Cancel drops
 * the changes. On a phone the widgets stack, in order.
 */
export function HomeWidgets({
  workspaceId,
  canEdit,
  editing,
  onEditingChange,
  canUse,
  isMobile,
  data,
}: {
  workspaceId: string;
  canEdit: boolean;
  editing: boolean;
  onEditingChange: (editing: boolean) => void;
  canUse: (feature: FeatureKey) => boolean;
  isMobile: boolean;
  data: Omit<HomeWidgetData, 'interactive'>;
}) {
  const [saved, setSaved] = useState<HomeWidget[]>([]);
  const [draft, setDraft] = useState<HomeWidget[]>([]);
  const [saving, setSaving] = useState(false);
  const [configuring, setConfiguring] = useState<string | null>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [columns, setColumns] = useState(6);
  const layer = useRef<HTMLDivElement>(null);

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
  }, [isMobile, editing, saved.length]);

  const kinds = useMemo(() => availableWidgetKinds(canUse), [canUse]);
  const shown = visibleWidgets(editing ? draft : saved, canUse);
  const placed = useMemo(() => placeWidgets(shown, columns), [shown, columns]);
  const configured = configuring ? draft.find((widget) => widget.id === configuring) ?? null : null;

  const cancel = useCallback(() => {
    setConfiguring(null);
    onEditingChange(false);
  }, [onEditingChange]);

  const done = useCallback(async () => {
    setSaving(true);
    try {
      // Every widget is saved with the cell it shows, so the desk stays as arranged.
      const cells = new Map(placeWidgets(draft, columns).map((w) => [w.id, w]));
      const layout = isMobile ? draft : draft.map((w) => cells.get(w.id) ?? w);
      setSaved(await saveHomeWidgets(workspaceId, layout));
      onEditingChange(false);
    } catch (error) {
      toast({ tone: 'error', title: 'Widgets not saved', detail: error instanceof Error ? error.message : undefined });
    } finally {
      setSaving(false);
    }
  }, [columns, draft, isMobile, onEditingChange, workspaceId]);

  const add = (type: HomeWidget['type']) => {
    const kind = kinds.find((k) => k.type === type);
    if (!kind) return;
    const next = addWidget(draft, kind);
    setDraft(next);
    if (kind.configurable && next.length > draft.length) setConfiguring(next[next.length - 1].id);
  };

  // Pointer position in grid pixels (inside the padding, scroll included).
  const gridPoint = (event: PointerEvent) => {
    const element = layer.current!;
    const box = element.getBoundingClientRect();
    return {
      x: event.clientX - box.left + element.scrollLeft - DESK_PADDING,
      y: event.clientY - box.top + element.scrollTop - DESK_PADDING,
    };
  };

  const startDrag = (event: PointerEvent<HTMLDivElement>, widget: PlacedWidget) => {
    if (!editing || isMobile || event.button !== 0) return;
    if ((event.target as HTMLElement).closest('button')) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const point = gridPoint(event);
    const left = widget.x * DESK_PITCH;
    const top = widget.y * DESK_PITCH;
    setDrag({ id: widget.id, dx: point.x - left, dy: point.y - top, left, top });
  };

  const moveDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (!drag) return;
    const point = gridPoint(event);
    setDrag({ ...drag, left: point.x - drag.dx, top: point.y - drag.dy });
  };

  const target = drag
    ? { x: Math.round(drag.left / DESK_PITCH), y: Math.round(drag.top / DESK_PITCH) }
    : null;
  const targetOk = drag && target ? canDropWidget(draft, drag.id, target.x, target.y, columns) : false;

  const endDrag = () => {
    if (drag && target && targetOk) setDraft((current) => dropWidget(current, drag.id, target.x, target.y, columns));
    setDrag(null);
  };

  const onCardKey = (event: KeyboardEvent<HTMLDivElement>, widget: PlacedWidget) => {
    if (!editing || !event.altKey) return;
    const step = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[event.key];
    if (!step) return;
    event.preventDefault();
    setDraft((current) => dropWidget(current, widget.id, widget.x + step[0], widget.y + step[1], columns));
  };

  const editControls = (widget: HomeWidget) => (
    <>
      <button
        type="button"
        aria-label={`Remove ${widgetKind(widget.type)?.label}`}
        title="Remove"
        onClick={() => setDraft((current) => removeWidget(current, widget.id))}
        className="absolute left-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-neutral-800/90 text-white shadow hover:bg-neutral-700"
      >
        <Minus size={12} />
      </button>
      <div className="absolute bottom-1.5 right-1.5 flex items-center gap-0.5 bg-neutral-900/80 p-0.5">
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
            onClick={() => setDraft((current) => updateWidget(current, widget.id, { size }))}
            className={cn(
              'h-5 w-5 text-[10px] font-semibold',
              widget.size === size ? 'bg-white text-neutral-900' : 'text-white/80 hover:bg-white/15',
            )}
          >
            {SIZE_LETTER[size]}
          </button>
        ))}
      </div>
    </>
  );

  const configDialog = (
    <HomeWidgetConfigDialog
      widget={configured}
      onClose={() => setConfiguring(null)}
      onSave={(config) => {
        if (configuring) setDraft((current) => updateWidget(current, configuring, { config }));
        setConfiguring(null);
      }}
    />
  );

  const gallery = (
    <section
      aria-label="Widget gallery"
      data-testid="home-widgets-gallery"
      className={cn(
        'bg-black/55 p-3 text-white shadow-2xl backdrop-blur-xl',
        isMobile ? 'w-full' : 'absolute bottom-6 left-1/2 z-30 w-[min(56rem,calc(100%-4rem))] -translate-x-1/2',
      )}
    >
      <div className="mb-2 flex items-center justify-between gap-3">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-white/60">
          Drag a widget anywhere on the desk · Add
        </span>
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
  );

  if (!editing && shown.length === 0) {
    if (!canEdit) return null;
    return (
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
    );
  }

  // Phone: the widgets stack in order, the gallery under them.
  if (isMobile) {
    return (
      <aside aria-label="Widgets" data-testid="home-widgets" className="flex w-full shrink-0 flex-col gap-4 px-6 pt-6">
        {shown.length > 0 && (
          <div className="grid grid-flow-row-dense grid-cols-2 auto-rows-[9rem] gap-3">
            {shown.map((widget) => (
              <div key={widget.id} data-testid={`home-widget-${widget.type}`} className={cn(cardClass, SIZE_CLASS[widget.size])}>
                <HomeWidgetView widget={widget} data={{ ...data, interactive: !editing }} />
                {editing && editControls(widget)}
              </div>
            ))}
          </div>
        )}
        {editing && gallery}
        {configDialog}
      </aside>
    );
  }

  const rows = placed.reduce((max, w) => Math.max(max, w.y + widgetSpan(w.size).h), 0) + (editing ? 2 : 0);

  return (
    <>
      <div
        ref={layer}
        aria-label="Widgets"
        data-testid="home-widgets"
        className={cn('absolute inset-0 z-20 overflow-auto p-8', editing ? 'pb-56' : 'pointer-events-none')}
      >
        <div className="relative" style={{ width: columns * DESK_PITCH - DESK_GAP, height: Math.max(0, rows * DESK_PITCH - DESK_GAP) }}>
          {editing && drag && target && (
            <div
              aria-hidden
              className={cn(
                'absolute border-2 border-dashed',
                targetOk ? 'border-white/80 bg-white/10' : 'border-red-400/80 bg-red-500/10',
              )}
              style={{
                left: target.x * DESK_PITCH,
                top: target.y * DESK_PITCH,
                width: widgetSpan(placed.find((w) => w.id === drag.id)!.size).w * DESK_PITCH - DESK_GAP,
                height: widgetSpan(placed.find((w) => w.id === drag.id)!.size).h * DESK_PITCH - DESK_GAP,
              }}
            />
          )}
          {placed.map((widget) => {
            const { w, h } = widgetSpan(widget.size);
            const dragging = drag?.id === widget.id;
            return (
              <div
                key={widget.id}
                data-testid={`home-widget-${widget.type}`}
                tabIndex={editing ? 0 : undefined}
                onPointerDown={(event) => startDrag(event, widget)}
                onPointerMove={moveDrag}
                onPointerUp={endDrag}
                onPointerCancel={() => setDrag(null)}
                onKeyDown={(event) => onCardKey(event, widget)}
                aria-label={editing ? `${widgetKind(widget.type)?.label}: drag it, or Alt and the arrow keys` : undefined}
                className={cn(
                  cardClass,
                  'pointer-events-auto absolute',
                  editing && 'cursor-grab touch-none select-none outline-1 outline-white/30 focus-visible:outline focus-visible:outline-2',
                  dragging && 'z-10 cursor-grabbing opacity-90 shadow-2xl',
                  !dragging && 'transition-[left,top] duration-150',
                )}
                style={{
                  left: dragging ? drag.left : widget.x * DESK_PITCH,
                  top: dragging ? drag.top : widget.y * DESK_PITCH,
                  width: w * DESK_PITCH - DESK_GAP,
                  height: h * DESK_PITCH - DESK_GAP,
                }}
              >
                <HomeWidgetView widget={widget} data={{ ...data, interactive: !editing }} />
                {editing && editControls(widget)}
              </div>
            );
          })}
        </div>
      </div>
      {editing && gallery}
      {configDialog}
    </>
  );
}

