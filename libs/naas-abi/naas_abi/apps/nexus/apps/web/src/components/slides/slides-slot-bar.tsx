'use client';

import { useEffect, useState, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { ChevronDown, ChevronLeft, ChevronRight, CornerDownRight, ImageIcon, Plus, Trash2 } from 'lucide-react';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { Input } from '@/components/ui/input';
import {
  addItem,
  chosenArrangement,
  itemPlace,
  moveItem,
  plainText,
  presetFor,
  removeItem,
  setSlot,
  type DeckDocument,
  type DeckItem,
  type DeckPicture,
  type DeckSlide,
  type LayoutEntry,
  type SlotKind,
} from '@/lib/slides-deck';
import { cn } from '@/lib/utils';
import type { SlotTarget } from './slides-slot-bridge';

function IconButton({
  label,
  onClick,
  disabled,
  children,
  testId,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  children: ReactNode;
  testId?: string;
}) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={onClick}
      disabled={disabled}
      data-testid={testId}
      className="inline-flex h-7 w-7 items-center justify-center text-muted-foreground hover:bg-muted hover:text-foreground disabled:pointer-events-none disabled:opacity-40"
    >
      {children}
    </button>
  );
}

function Divider() {
  return <span className="mx-1 h-4 w-px bg-border" aria-hidden />;
}

/** The value of a slide's slot with one more, one less or a moved item, if a preset places it. */
function placeable(layout: LayoutEntry, slide: DeckSlide, slot: string, next: DeckDocument): boolean {
  const view = layout.slots[slot];
  const after = next.slides.find((s) => s.id === slide.id);
  if (!view || !after) return false;
  return presetFor(view, after.slots[slot], chosenArrangement(after, layout, slot)) !== null;
}

/**
 * The bar over the preview of a deck on layouts: the slide's menu (its layout, Change layout,
 * Duplicate, Delete), then what the box being edited takes: items added, removed and moved (the
 * preset follows), a graph's arrangement, a section's tab label, a picture. Quiet: words only
 * where an icon would not say it.
 */
export function SlidesSlotBar({
  document,
  slide,
  index,
  layout,
  layoutName,
  selection,
  disabled,
  newItem,
  onChange,
  onPicture,
  slideMenu,
  trailing,
}: {
  document: DeckDocument;
  slide: DeckSlide | null;
  index: number;
  layout: LayoutEntry | null;
  layoutName: string;
  selection: SlotTarget | null;
  disabled?: boolean;
  /** A new item of a structured slot, its required fields filled with a word to type over. */
  newItem: (slot: string, number: number) => DeckItem;
  /** A change of the document; `focus` is the box to type in once it is drawn. */
  onChange: (next: DeckDocument, focus?: SlotTarget | null) => void;
  onPicture: (slot: string, value: DeckPicture | null) => void;
  slideMenu: MenuEntry[];
  trailing?: ReactNode;
}) {
  const t = useTranslations('slides.bar');
  const tc = useTranslations('slides.choices');
  const tabSlot = layout
    ? Object.entries(layout.slots).find(([, view]) => view.shown === 'tabs')
    : undefined;
  const tabValue = slide && tabSlot ? String(slide.slots[tabSlot[0]] ?? '') : '';
  const [tab, setTab] = useState(tabValue);
  useEffect(() => setTab(tabValue), [tabValue, slide?.id]);

  if (!slide || !layout) return <div className="h-10 shrink-0 border-b border-border/60" />;

  const onSlide = selection && selection.slide === slide.id ? selection : null;
  const view = onSlide?.slot ? layout.slots[onSlide.slot] : undefined;
  const kind = view?.kind as SlotKind | undefined;
  const structured = kind === 'items' || kind === 'tree';
  const choice = Object.entries(layout.slots).find(([, v]) => v.kind === 'choice' && v.choices?.length);
  const choiceValue = choice ? String(slide.slots[choice[0]] ?? choice[1].choices?.[0] ?? '') : '';

  let items: ReactNode = null;
  if (onSlide?.slot && structured && kind) {
    const slot = onSlide.slot;
    const key = onSlide.item;
    const value = slide.slots[slot];
    const place = key ? itemPlace(slide, slot, kind, key) : { index: -1, count: 0 };
    const number = (kind === 'items' ? (Array.isArray(value) ? value.length : 0) : 0) + 1;
    const beside = addItem(document, slide.id, slot, kind, key, newItem(slot, number));
    const under = kind === 'tree' && key ? addItem(document, slide.id, slot, kind, key, newItem(slot, number), { under: true }) : null;
    const removed = key ? removeItem(document, slide.id, slot, kind, key) : null;
    const nextKey = (k: string | null) => {
      if (!k) return null;
      if (kind === 'items') return String(Number(k) + 1);
      if (k === 'root') return '1';
      const parts = k.split('.');
      parts[parts.length - 1] = String(Number(parts[parts.length - 1]) + 1);
      return parts.join('.');
    };
    const focusOn = (item: string | null): SlotTarget => ({
      slide: slide.id,
      slot,
      kind,
      item,
      field: Object.keys(view?.fields || {})[0] ?? null,
      index: null,
    });
    const movedKey = (by: -1 | 1) => {
      if (!key || key === 'root') return null;
      const parts = key.split('.');
      parts[parts.length - 1] = String(Number(parts[parts.length - 1]) + by);
      return parts.join('.');
    };
    items = (
      <>
        <Divider />
        {key && key !== 'root' ? (
          <span className="px-1 text-xs tabular-nums text-muted-foreground">
            {t('itemOf', { index: place.index + 1, count: place.count })}
          </span>
        ) : null}
        <IconButton
          label={t('moveEarlier')}
          disabled={disabled || !key || key === 'root' || place.index <= 0}
          onClick={() => key && onChange(moveItem(document, slide.id, slot, kind, key, -1), { ...focusOn(movedKey(-1)) })}
          testId="slides-item-earlier"
        >
          <ChevronLeft size={14} />
        </IconButton>
        <IconButton
          label={t('moveLater')}
          disabled={disabled || !key || key === 'root' || place.index >= place.count - 1}
          onClick={() => key && onChange(moveItem(document, slide.id, slot, kind, key, 1), { ...focusOn(movedKey(1)) })}
          testId="slides-item-later"
        >
          <ChevronRight size={14} />
        </IconButton>
        {kind === 'tree' && key !== 'root' ? (
          <IconButton
            label={t('addBeside')}
            disabled={disabled || !placeable(layout, slide, slot, beside)}
            onClick={() => onChange(beside, focusOn(nextKey(key)))}
            testId="slides-item-add"
          >
            <Plus size={14} />
          </IconButton>
        ) : kind === 'items' ? (
          <IconButton
            label={t('addItem')}
            disabled={disabled || !placeable(layout, slide, slot, beside)}
            onClick={() => onChange(beside, focusOn(key ? nextKey(key) : String(number)))}
            testId="slides-item-add"
          >
            <Plus size={14} />
          </IconButton>
        ) : null}
        {under && key && key.split('.').length < 2 ? (
          <IconButton
            label={t('addBelow')}
            disabled={disabled || !placeable(layout, slide, slot, under)}
            onClick={() => onChange(under, null)}
            testId="slides-item-add-below"
          >
            <CornerDownRight size={14} />
          </IconButton>
        ) : null}
        <IconButton
          label={t('removeItem')}
          disabled={disabled || !removed || key === 'root' || !placeable(layout, slide, slot, removed)}
          onClick={() => removed && onChange(removed, null)}
          testId="slides-item-remove"
        >
          <Trash2 size={13} />
        </IconButton>
      </>
    );
  }

  const picture =
    onSlide?.slot && kind === 'image' ? (
      <>
        <Divider />
        <button
          type="button"
          onClick={() => onPicture(onSlide.slot as string, (slide.slots[onSlide.slot as string] as DeckPicture) ?? null)}
          disabled={disabled}
          className="inline-flex h-7 items-center gap-1.5 px-2 text-xs text-foreground hover:bg-muted disabled:opacity-40"
          data-testid="slides-picture-choose"
        >
          <ImageIcon size={13} />
          {slide.slots[onSlide.slot] ? t('replacePicture') : t('choosePicture')}
        </button>
      </>
    ) : null;

  const tabCapacity = tabSlot?.[1].capacity;
  const tabCount = plainText(tab).length;
  const commitTab = () => {
    if (!tabSlot || tab === tabValue) return;
    onChange(setSlot(document, slide.id, tabSlot[0], tab.trim()), null);
  };

  return (
    <div
      className="flex h-10 shrink-0 items-center gap-1 border-b border-border/60 px-2 text-xs"
      data-testid="slides-slot-bar"
    >
      <Menu
        items={slideMenu}
        testId="slides-slide-menu"
        itemTestIdPrefix="slides-slide-menuitem-"
        trigger={
          <button
            type="button"
            className="inline-flex h-7 items-center gap-1.5 px-2 text-xs text-foreground hover:bg-muted data-[state=open]:bg-muted"
          >
            <span className="tabular-nums text-muted-foreground">{index + 1}</span>
            <span className="font-medium">{layoutName}</span>
            <ChevronDown size={11} className="opacity-60" />
          </button>
        }
      />
      {choice ? (
        <>
          <Divider />
          <div role="radiogroup" aria-label={t('arrangement')} className="flex items-center">
            {(choice[1].choices || []).map((option) => (
              <button
                key={option}
                type="button"
                role="radio"
                aria-checked={choiceValue === option}
                disabled={disabled}
                onClick={() => choiceValue !== option && onChange(setSlot(document, slide.id, choice[0], option), null)}
                data-testid={`slides-choice-${option}`}
                className={cn(
                  'h-7 px-2 text-xs',
                  choiceValue === option
                    ? 'bg-muted font-medium text-foreground ring-1 ring-inset ring-border'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                {tc.has(option as never) ? tc(option as never) : option}
              </button>
            ))}
          </div>
        </>
      ) : null}
      {tabSlot ? (
        <>
          <Divider />
          <label className="flex items-center gap-2 text-muted-foreground">
            {t('tabLabel')}
            <Input
              value={tab}
              disabled={disabled}
              onChange={(event) => setTab(event.target.value)}
              onBlur={commitTab}
              onKeyDown={(event) => {
                if (event.key === 'Enter') (event.target as HTMLInputElement).blur();
              }}
              placeholder={String(slide.slots[layout.slots.title ? 'title' : ''] ?? '')}
              className="h-7 w-44 text-xs"
              data-testid="slides-tab-label"
            />
            {tabCapacity && tab ? (
              <span className={cn('tabular-nums', tabCount > tabCapacity ? 'text-destructive' : 'text-muted-foreground/70')}>
                {tabCount} / {tabCapacity}
              </span>
            ) : null}
          </label>
        </>
      ) : null}
      {items}
      {picture}
      <div className="ms-auto flex min-w-0 items-center gap-2">{trailing}</div>
    </div>
  );
}
