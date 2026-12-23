import { describe, expect, it, vi } from 'vitest';
import { createElement } from 'react';
import { renderWithIntl as renderToStaticMarkup } from '@/i18n/testing';
import {
  buildSlidesEditMenu,
  buildSlidesInsertMenu,
  isSlidesTypingTarget,
  SlidesMenuBar,
} from './slides-menu-bar';


/** The words the menu bar hands its builders, in English. */
const editLabels = { undo: 'Undo', redo: 'Redo', duplicate: 'Duplicate Slide', delete: 'Delete Slide', changeLayout: 'Change Layout…' };
const insertLabels = { newSlide: 'New Slide…', duplicate: 'Duplicate Slide' };

describe('buildSlidesEditMenu', () => {
  it('keeps Undo/Redo disabled, groups Duplicate / Delete Slide, then Change Layout', () => {
    const onChangeLayout = vi.fn();
    const items = buildSlidesEditMenu({
      labels: editLabels,
      canDuplicate: true,
      canDelete: true,
      mod: '⌘',
      onDuplicate: vi.fn(),
      onDelete: vi.fn(),
      canChangeLayout: true,
      onChangeLayout,
    });
    expect(items.map((item) => item.id)).toEqual([
      'undo',
      'redo',
      'sep-history',
      'duplicate',
      'delete',
      'sep-layout',
      'change-layout',
    ]);
    expect(items[0].disabled).toBe(true);
    expect(items[1].disabled).toBe(true);
    expect(items[3].label).toBe('Duplicate Slide');
    expect(items[4].label).toBe('Delete Slide');
    expect(items[4].shortcut).toBe('Del');
    expect(items[6].label).toBe('Change Layout…');
    expect(items[6].disabled).toBe(false);
    items[6].onSelect?.();
    expect(onChangeLayout).toHaveBeenCalled();
    // No Manual edit: a deck on layouts is edited in its slots, in place.
    expect(items.some((item) => item.id === 'manual-edit')).toBe(false);
  });

  it('disables Delete Slide on the last slide, and Change Layout without a deck on layouts', () => {
    const items = buildSlidesEditMenu({
      labels: editLabels,
      canDuplicate: true,
      canDelete: false,
      mod: 'Ctrl+',
      onDuplicate: vi.fn(),
      onDelete: vi.fn(),
    });
    expect(items.find((item) => item.id === 'delete')?.disabled).toBe(true);
    expect(items.find((item) => item.id === 'change-layout')?.disabled).toBe(true);
  });
});

describe('buildSlidesInsertMenu', () => {
  it('opens the layout gallery from New Slide, then Duplicate Slide', () => {
    const onInsert = vi.fn();
    const items = buildSlidesInsertMenu({
      labels: insertLabels,
      canInsert: true,
      canDuplicate: true,
      mod: '⌘',
      onInsert,
      onDuplicate: vi.fn(),
    });
    expect(items.map((item) => item.label)).toEqual(['New Slide…', 'Duplicate Slide']);
    expect(items[0].kind).toBeUndefined();
    items[0].onSelect?.();
    expect(onInsert).toHaveBeenCalledWith();
  });
});

describe('isSlidesTypingTarget', () => {
  it('treats inputs and Monaco as typing', () => {
    expect(isSlidesTypingTarget({ tagName: 'INPUT' })).toBe(true);
    expect(isSlidesTypingTarget({ tagName: 'TEXTAREA' })).toBe(true);
    expect(
      isSlidesTypingTarget({
        tagName: 'DIV',
        closest: (selector: string) => selector.includes('.monaco-editor'),
      }),
    ).toBe(true);
    expect(isSlidesTypingTarget({ tagName: 'BUTTON' })).toBe(false);
  });
});

describe('SlidesMenuBar', () => {
  it('shows File Edit View Insert on a deck', () => {
    const html = renderToStaticMarkup(
      createElement(SlidesMenuBar, {
        onNewPresentation: () => {},
        onCommit: () => {},
        onInsertSlide: () => {},
        onDuplicateSlide: () => {},
        onDeleteSlide: () => {},
        mode: 'preview',
        onModeChange: () => {},
        onRefresh: () => {},
      }),
    );
    expect(html).toContain('File');
    expect(html).toContain('Edit');
    expect(html).toContain('View');
    expect(html).toContain('Insert');
    expect(html).toContain('data-testid="slides-menu-edit"');
    expect(html).toContain('data-testid="slides-menu-insert"');
    expect(html).not.toContain('data-testid="slides-manual-edit-toggle"');
  });

  it('still shows Edit, View and Insert (disabled) on index-style pages', () => {
    const html = renderToStaticMarkup(
      createElement(SlidesMenuBar, {
        onNewPresentation: () => {},
      }),
    );
    expect(html).toContain('File');
    expect(html).toContain('data-testid="slides-menu-edit"');
    expect(html).toContain('data-testid="slides-menu-insert"');
    expect(html).toContain('data-testid="slides-menu-view"');
  });
});
