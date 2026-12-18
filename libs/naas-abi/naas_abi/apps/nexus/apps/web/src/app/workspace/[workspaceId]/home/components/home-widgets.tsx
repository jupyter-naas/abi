'use client';

import { useCallback, useEffect, useMemo, useState, type KeyboardEvent } from 'react';
import { Minus, Pencil, Plus } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { toast } from '@/components/ui/toast';
import type { FeatureKey } from '@/lib/feature-access';
import {
  HOME_WIDGET_SIZES,
  MAX_HOME_WIDGETS,
  addWidget,
  availableWidgetKinds,
  fetchHomeWidgets,
  moveWidget,
  removeWidget,
  saveHomeWidgets,
  updateWidget,
  visibleWidgets,
  widgetKind,
  type HomeWidget,
  type HomeWidgetSize,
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

/**
 * The widgets of the Home desk (#2078), a column of frosted cards over the wallpaper.
 * Members see them; owners and admins (`canEdit`) open the edit mode from Home › Edit ›
 * Edit widgets…: remove, resize, reorder (drag, or Alt + arrows), add from the gallery,
 * then Done saves the whole layout and Cancel drops the changes.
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
  const [dragged, setDragged] = useState<string | null>(null);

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
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editing]);

  const kinds = useMemo(() => availableWidgetKinds(canUse), [canUse]);
  const shown = visibleWidgets(editing ? draft : saved, canUse);
  const configured = configuring ? draft.find((widget) => widget.id === configuring) ?? null : null;

  const cancel = useCallback(() => {
    setConfiguring(null);
    onEditingChange(false);
  }, [onEditingChange]);

  const done = useCallback(async () => {
    setSaving(true);
    try {
      setSaved(await saveHomeWidgets(workspaceId, draft));
      onEditingChange(false);
    } catch (error) {
      toast({ tone: 'error', title: 'Widgets not saved', detail: error instanceof Error ? error.message : undefined });
    } finally {
      setSaving(false);
    }
  }, [draft, onEditingChange, workspaceId]);

  const onCardKey = (event: KeyboardEvent<HTMLDivElement>, id: string) => {
    if (!editing || !event.altKey) return;
    const offset = { ArrowUp: -1, ArrowLeft: -1, ArrowDown: 1, ArrowRight: 1 }[event.key];
    if (!offset) return;
    event.preventDefault();
    setDraft((current) => moveWidget(current, id, { offset }));
  };

  if (!editing && shown.length === 0) {
    if (!canEdit) return null;
    return (
      <div className={cn('flex shrink-0 items-end justify-end', isMobile ? 'px-6 pt-4' : 'p-8')}>
        <button
          type="button"
          onClick={() => onEditingChange(true)}
          className="flex items-center gap-1.5 bg-black/25 px-3 py-1.5 text-[12px] font-medium text-white/85 backdrop-blur-md hover:bg-black/40"
          data-testid="home-widgets-add"
        >
          <Plus size={13} /> Add widgets
        </button>
      </div>
    );
  }

  return (
    <aside
      aria-label="Widgets"
      data-testid="home-widgets"
      className={cn('flex shrink-0 flex-col gap-4 overflow-y-auto', isMobile ? 'w-full px-6 pt-6' : 'p-8 pl-0')}
    >
      {editing && (
        <div className="flex items-center justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={cancel} disabled={saving}>
            Cancel
          </Button>
          <Button size="sm" onClick={() => void done()} disabled={saving} data-testid="home-widgets-done">
            {saving ? 'Saving…' : 'Done'}
          </Button>
        </div>
      )}

      {shown.length > 0 && (
        <div
          className={cn(
            'grid grid-flow-row-dense gap-3',
            isMobile ? 'grid-cols-2 auto-rows-[9rem]' : 'grid-cols-[repeat(2,10rem)] auto-rows-[10rem]',
          )}
        >
          {shown.map((widget) => (
            <div
              key={widget.id}
              data-testid={`home-widget-${widget.type}`}
              tabIndex={editing ? 0 : undefined}
              draggable={editing}
              onDragStart={() => setDragged(widget.id)}
              onDragEnd={() => setDragged(null)}
              onDragOver={(event) => {
                if (!editing || !dragged || dragged === widget.id) return;
                event.preventDefault();
                setDraft((current) => moveWidget(current, dragged, { targetId: widget.id }));
              }}
              onKeyDown={(event) => onCardKey(event, widget.id)}
              aria-label={editing ? `${widgetKind(widget.type)?.label}: Alt and the arrow keys move it` : undefined}
              className={cn(
                'relative min-w-0 overflow-hidden bg-black/40 p-3 text-white shadow-lg backdrop-blur-md',
                SIZE_CLASS[widget.size],
                editing && 'cursor-grab outline-1 outline-white/30 focus-visible:outline focus-visible:outline-2',
                dragged === widget.id && 'opacity-60',
              )}
            >
              <HomeWidgetView widget={widget} data={{ ...data, interactive: !editing }} />
              {editing && (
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
              )}
            </div>
          ))}
        </div>
      )}

      {editing && (
        <section
          aria-label="Widget gallery"
          data-testid="home-widgets-gallery"
          className={cn('bg-black/45 p-3 text-white shadow-lg backdrop-blur-md', !isMobile && 'w-[20.75rem]')}
        >
          <div className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-white/60">Add a widget</div>
          <ul className="space-y-1">
            {kinds.map((kind) => (
              <li key={kind.type}>
                <button
                  type="button"
                  disabled={draft.length >= MAX_HOME_WIDGETS}
                  data-testid={`home-widgets-gallery-${kind.type}`}
                  onClick={() => {
                    const next = addWidget(draft, kind);
                    setDraft(next);
                    if (kind.configurable && next.length > draft.length) setConfiguring(next[next.length - 1].id);
                  }}
                  className="flex w-full items-start gap-2 px-2 py-1.5 text-left hover:bg-white/10 disabled:opacity-50"
                >
                  <Plus size={14} className="mt-0.5 shrink-0 text-white/70" />
                  <span className="min-w-0">
                    <span className="block text-[13px] font-medium">{kind.label}</span>
                    <span className="block text-[12px] text-white/65">{kind.description}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <HomeWidgetConfigDialog
        widget={configured}
        onClose={() => setConfiguring(null)}
        onSave={(config) => {
          if (configuring) setDraft((current) => updateWidget(current, configuring, { config }));
          setConfiguring(null);
        }}
      />
    </aside>
  );
}
