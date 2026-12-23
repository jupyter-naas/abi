'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react';
import { Pencil, Plus, Trash2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { inlineStep, isRtlElement } from '@/i18n/bidi';
import { UserError } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { useConfirm } from '@/components/ui/dialogs';
import { toast } from '@/components/ui/toast';
import type { FeatureKey } from '@/lib/feature-access';
import {
  DESK_GAP,
  DESK_PITCH,
  MAX_HOME_WIDGETS,
  addWidget,
  availableWidgetKinds,
  canDropWidget,
  cellsUnder,
  clampToDesk,
  deskCells,
  deskPitch,
  deskRows,
  dropWidget,
  fetchHomeWidgets,
  nearestCell,
  placeIcons,
  placeWidgets,
  removeWidget,
  saveHomeWidgets,
  updateWidget,
  visibleWidgets,
  widgetSpan,
  type DeskBox,
  type HomeWidget,
  type HomeWidgetConfig,
  type HomeWidgetSize,
  type PlacedWidget,
} from '@/lib/home-widgets';
import { cn } from '@/lib/utils';
import { HomeWidgetConfigDialog } from './home-widget-config-dialog';
import { HomeWidgetView, type HomeWidgetData } from './home-widget-views';
import { CHAT_LAUNCHER_INSET, CORNER_BUTTON_CLASS, CORNER_GAP, useChatLauncherShown } from '@/components/shell/chat-launcher';
import { useWorkspaceStore } from '@/stores/workspace';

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

const cardClass = 'group/widget relative min-w-0 overflow-hidden bg-black/55 p-3 text-white shadow-lg backdrop-blur-md';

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
  /** Rows the card may move over: the visible page, or the desk when it is taller. */
  rows: number;
  /** Cells under the floating corner buttons: no widget goes there. */
  blocked: DeskBox[];
}

interface Drag {
  id: string;
  /** From the start of the desk's line, in px (see fromLineStart). */
  left: number;
  top: number;
  /** Rows the card may move over, and the cells it may not land on (see Press). */
  rows: number;
  blocked: DeskBox[];
}

/**
 * The Home desk (#2078): the icons and the widgets on one grid over the wallpaper. An
 * icon takes a cell, a widget a block of cells; widgets never overlap, and the icons fill
 * the cells they leave, row by row. Members see the widgets; owners and admins
 * (`canEdit`) drag a widget to free cells, and with its two square buttons edit it (size,
 * title, content: Save applies) or remove it (asked first), each saved at once. Home › Edit › Edit widgets…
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
  const { confirm, dialog: confirmDialog } = useConfirm();
  const t = useTranslations('home.widgets');
  const tc = useTranslations('common');
  const kindLabel = (type: HomeWidget['type']) => t(`kinds.${type}.label`);
  const [drag, setDrag] = useState<Drag | null>(null);
  /** Columns of the desk, and their pitch: the cells stretch so the columns fill its width. */
  const [{ columns, pitch }, setGrid] = useState({ columns: 10, pitch: DESK_PITCH });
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
    const measure = () => {
      const width = element.clientWidth - 2 * DESK_PADDING;
      setGrid({ columns: deskCells(width), pitch: deskPitch(width) });
    };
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
  /** Rows the desk draws: its content, and four free rows to drop on in the edit mode. */
  const rows = useMemo(() => {
    const bottom = Math.max(
      ...placed.map((w) => w.y + widgetSpan(w.size).h),
      ...iconCells.map((c) => c.y + 1),
      0,
    );
    return bottom + (editing ? 4 : 0);
  }, [placed, iconCells, editing]);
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
        toast({ tone: 'error', title: t('notSaved'), detail: error instanceof UserError ? error.text : error instanceof Error ? error.message : undefined });
      }
    },
    [saved, withCells, workspaceId, t],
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
      toast({ tone: 'error', title: t('allNotSaved'), detail: error instanceof UserError ? error.text : error instanceof Error ? error.message : undefined });
    } finally {
      setSaving(false);
    }
  }, [draft, onEditingChange, withCells, workspaceId, t]);

  const add = (type: HomeWidget['type']) => {
    const kind = kinds.find((k) => k.type === type);
    if (!kind) return;
    const next = addWidget(draft, kind);
    setDraft(next);
    if (kind.configurable && next.length > draft.length) setConfiguring(next[next.length - 1].id);
  };

  // --- Dragging (admins; a press that moves is a drag, else a click) -----------------

  /**
   * How far a span of the screen (from `left` to `right`, in px) starts from the start of the
   * desk's line: its left edge left to right, its right edge right to left. A widget's `x` counts
   * columns from the start of the line, as the icons fill it, so a desk arranged in one direction
   * shows mirrored in the other. (A right-to-left scroll offset is negative.)
   */
  const fromLineStart = (element: HTMLElement, left: number, right: number) => {
    const box = element.getBoundingClientRect();
    const offset = isRtlElement(element) ? box.right - right - element.scrollLeft : left - box.left + element.scrollLeft;
    return offset - DESK_PADDING;
  };

  const gridPoint = (event: PointerEvent) => {
    const element = layer.current!;
    const box = element.getBoundingClientRect();
    return {
      x: fromLineStart(element, event.clientX, event.clientX),
      y: event.clientY - box.top + element.scrollTop - DESK_PADDING,
    };
  };

  /** The cells the floating corner buttons (Add widgets, chat) cover, where they stand now. */
  const cornerCells = (): DeskBox[] => {
    const element = layer.current;
    if (!element) return [];
    const box = element.getBoundingClientRect();
    const buttons = Array.from(document.querySelectorAll<HTMLElement>('[data-desk-corner]'));
    return buttons.flatMap((button) => {
      const rect = button.getBoundingClientRect();
      const cells = cellsUnder(
        fromLineStart(element, rect.left, rect.right),
        rect.top - box.top + element.scrollTop - DESK_PADDING,
        rect.width,
        rect.height,
        pitch,
      );
      return cells ? [cells] : [];
    });
  };

  const onPointerDown = (event: PointerEvent<HTMLDivElement>, widget: PlacedWidget) => {
    if (!canEdit || isMobile || event.button !== 0) return;
    if ((event.target as HTMLElement).closest('[data-widget-control]')) return;
    const point = gridPoint(event);
    const element = layer.current!;
    const style = getComputedStyle(element);
    const frame = element.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
    press.current = {
      id: widget.id,
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      dx: point.x - widget.x * pitch,
      dy: point.y - widget.y * pitch,
      rows: Math.max(deskRows(frame, pitch), rows),
      blocked: cornerCells(),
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
    }
    const widget = placed.find((w) => w.id === started.id);
    if (!widget) return;
    const point = gridPoint(event);
    // The card stops at the edges of the desk: it never leaves the page.
    const spot = clampToDesk(point.x - started.dx, point.y - started.dy, widget.size, columns, started.rows, pitch);
    setDrag({ id: started.id, ...spot, rows: started.rows, blocked: started.blocked });
  };

  const target = drag ? nearestCell(drag.left, drag.top, pitch) : null;
  const targetOk = drag && target ? canDropWidget(current, drag.id, target.x, target.y, columns, drag.blocked) : false;

  const onPointerUp = () => {
    if (drag && target && targetOk) {
      const { id, blocked } = drag;
      const { x, y } = target;
      apply((widgets) => dropWidget(widgets, id, x, y, columns, blocked));
    }
    press.current = null;
    setDrag(null);
  };

  const onKey = (event: KeyboardEvent<HTMLDivElement>, widget: PlacedWidget) => {
    if (!canEdit || !event.altKey) return;
    // Alt + an arrow moves the widget one cell; along the line, toward the arrow in either direction.
    const along = inlineStep(event.key, event.currentTarget);
    const step = along ? [along, 0] : { ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
    if (!step) return;
    event.preventDefault();
    const blocked = cornerCells();
    apply((widgets) => dropWidget(widgets, widget.id, widget.x + step[0], widget.y + step[1], columns, blocked));
  };

  // --- A widget's controls: edit (size, title, content) and remove, asked first ------------

  const askRemove = async (widget: HomeWidget) => {
    const ok = await confirm({
      title: t('removeTitle', { kind: kindLabel(widget.type).toLowerCase() }),
      description: editing ? t('removeWhenDone') : t('removeForEveryone'),
      confirmLabel: tc('remove'),
    });
    if (ok) apply((widgets) => removeWidget(widgets, widget.id));
  };

  const squareButton =
    'flex h-7 w-7 items-center justify-center bg-black/60 text-white shadow hover:bg-black/80 focus-visible:outline focus-visible:outline-2 focus-visible:outline-white/70';

  // On a phone (no hover) they show in the edit mode only, so the cards stay clean.
  const controls = (widget: HomeWidget) =>
    canEdit && (editing || !isMobile) ? (
      <div
        data-widget-control
        className={cn(
          'absolute end-2 top-2 z-10 flex gap-1 transition-opacity',
          editing
            ? 'opacity-100'
            : 'opacity-0 focus-within:opacity-100 group-hover/widget:opacity-100 [@media(hover:none)]:opacity-100',
        )}
      >
        <button
          type="button"
          aria-label={t('editKind', { kind: kindLabel(widget.type) })}
          title={tc('edit')}
          data-testid={`home-widget-edit-${widget.id}`}
          onClick={() => setConfiguring(widget.id)}
          className={squareButton}
        >
          <Pencil size={13} />
        </button>
        <button
          type="button"
          aria-label={t('removeKind', { kind: kindLabel(widget.type) })}
          title={tc('remove')}
          data-testid={`home-widget-remove-${widget.id}`}
          onClick={() => void askRemove(widget)}
          className={cn(squareButton, 'hover:bg-red-600/90')}
        >
          <Trash2 size={13} />
        </button>
      </div>
    ) : null;

  const configDialog = (
    <HomeWidgetConfigDialog
      widget={configured}
      onClose={() => setConfiguring(null)}
      onSave={(change: { size: HomeWidgetSize; config: HomeWidgetConfig }) => {
        const id = configuring;
        setConfiguring(null);
        if (id) apply((widgets) => updateWidget(widgets, id, change));
      }}
    />
  );

  const gallery = editing ? (
    <section
      aria-label={t('gallery')}
      data-testid="home-widgets-gallery"
      className={cn(
        'bg-black/55 p-3 text-white shadow-2xl backdrop-blur-xl',
        isMobile ? 'mx-6 mt-4' : 'absolute bottom-6 left-1/2 z-30 w-[min(56rem,calc(100%-4rem))] -translate-x-1/2',
      )}
    >
      <div className="mb-2 flex items-center justify-between gap-3">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-white/60">{t('addOne')}</span>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={cancel} disabled={saving}>
            {tc('cancel')}
          </Button>
          <Button size="sm" onClick={() => void done()} disabled={saving} data-testid="home-widgets-done">
            {saving ? tc('saving') : tc('done')}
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
              className="flex w-full items-start gap-2 px-2 py-1.5 text-start hover:bg-white/10 disabled:opacity-50"
            >
              <Plus size={14} className="mt-0.5 shrink-0 text-white/70" />
              <span className="min-w-0">
                <span className="block text-[13px] font-medium">{kindLabel(kind.type)}</span>
                <span className="block truncate text-[12px] text-white/65">{t(`kinds.${kind.type}.description`)}</span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  ) : null;

  const addButton =
    canEdit && !editing ? <AddWidgetsButton isMobile={isMobile} onClick={() => onEditingChange(true)} /> : null;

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
                {controls(widget)}
              </div>
            ))}
          </div>
        )}
        {gallery}
        <div className="flex content-start flex-wrap items-start gap-x-7 gap-y-8 p-8 pb-28">
          {icons.map((icon) => (
            <div key={icon.key}>{icon.node}</div>
          ))}
        </div>
        {configDialog}
        {confirmDialog}
      </div>
    );
  }

  const draggedWidget = drag ? placed.find((w) => w.id === drag.id) : undefined;

  return (
    <>
      <div
        ref={layer}
        data-testid="home-desk"
        className={cn('absolute inset-0 overflow-auto p-8', editing && 'pb-56')}
      >
        <div className="relative" style={{ width: columns * pitch - DESK_GAP, height: Math.max(0, Math.max(rows, drag?.rows ?? 0) * pitch - DESK_GAP) }}>
          {icons.map((icon, index) => (
            <div
              key={icon.key}
              className="absolute flex justify-center transition-[inset-inline-start,top] duration-150"
              style={{
                insetInlineStart: iconCells[index].x * pitch,
                top: iconCells[index].y * pitch,
                width: pitch - DESK_GAP,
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
                insetInlineStart: target.x * pitch,
                top: target.y * pitch,
                width: widgetSpan(draggedWidget.size).w * pitch - DESK_GAP,
                height: widgetSpan(draggedWidget.size).h * pitch - DESK_GAP,
              }}
            />
          )}
          <div aria-label={t('label')} data-testid="home-widgets">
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
                  onKeyDown={(event) => onKey(event, widget)}
                  aria-label={canEdit ? t('dragHint', { kind: kindLabel(widget.type) }) : undefined}
                  className={cn(
                    cardClass,
                    'absolute',
                    canEdit && 'touch-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-white/60',
                    editing && 'cursor-grab select-none outline-1 outline-white/30',
                    dragging && 'z-20 cursor-grabbing select-none opacity-90 shadow-2xl',
                    !dragging && 'transition-[inset-inline-start,top,width,height] duration-150',
                  )}
                  style={{
                    insetInlineStart: dragging ? drag.left : widget.x * pitch,
                    top: dragging ? drag.top : widget.y * pitch,
                    width: w * pitch - DESK_GAP,
                    height: h * pitch - DESK_GAP,
                  }}
                >
                  <HomeWidgetView widget={widget} data={{ ...data, interactive: !editing }} />
                  {controls(widget)}
                </div>
              );
            })}
          </div>
        </div>
      </div>
      {addButton}
      {gallery}
      {configDialog}
      {confirmDialog}
    </>
  );
}

/**
 * Home's Add widgets button, for whoever edits the widgets, unless they hid it (Home › View; on
 * a phone it stays, with no View menu to bring it back). On a computer it sits before the chat
 * launcher, at its height, and takes the corner when the launcher is not there (the pane is
 * open, or the person hid it). Its own component, so the pane and the preference re-render the
 * button only, not the desk.
 */
function AddWidgetsButton({ isMobile, onClick }: { isMobile: boolean; onClick: () => void }) {
  const t = useTranslations('home.widgets');
  const visible = useWorkspaceStore((s) => s.homeAddWidgetsVisible);
  const chatLauncherShown = useChatLauncherShown();
  if (!visible && !isMobile) return null;
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        'flex items-center gap-1.5',
        CORNER_BUTTON_CLASS,
        isMobile ? 'mx-6 mt-4 h-9 self-end px-3 text-[12px] font-medium' : 'absolute z-40 h-11 px-4 text-[13px] font-medium',
      )}
      style={isMobile ? undefined : { insetInlineEnd: chatLauncherShown ? CHAT_LAUNCHER_INSET : CORNER_GAP, bottom: CORNER_GAP }}
      data-testid="home-widgets-add"
      data-desk-corner
    >
      <Plus size={14} /> {t('add')}
    </button>
  );
}
