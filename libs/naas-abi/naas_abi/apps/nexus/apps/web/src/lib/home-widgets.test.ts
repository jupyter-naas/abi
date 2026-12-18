import { describe, expect, it } from 'vitest';

import {
  HOME_WIDGET_CATALOG,
  MAX_HOME_WIDGETS,
  addWidget,
  availableWidgetKinds,
  isHttpUrl,
  linkLabel,
  canDropWidget,
  deskCells,
  dropWidget,
  placeWidgets,
  removeWidget,
  updateWidget,
  visibleWidgets,
  widgetKind,
  type HomeWidget,
} from './home-widgets';

const w = (id: string, type: HomeWidget['type'] = 'clock'): HomeWidget => ({ id, type, size: 'small', config: {} });
const only = (...features: string[]) => (feature: string) => features.includes(feature);

describe('availableWidgetKinds', () => {
  it('offers the widgets without a feature to everyone', () => {
    expect(availableWidgetKinds(only()).map((k) => k.type)).toEqual(['clock', 'note', 'links']);
  });

  it('offers a feature widget only when the feature is usable', () => {
    expect(availableWidgetKinds(only('files')).map((k) => k.type)).toEqual(['clock', 'note', 'links', 'starred']);
    expect(availableWidgetKinds(only('chat', 'files', 'apps'))).toHaveLength(HOME_WIDGET_CATALOG.length);
  });
});

describe('visibleWidgets', () => {
  it('hides the widgets of a feature the viewer cannot use, in order', () => {
    const layout = [w('a', 'conversations'), w('b', 'note'), w('c', 'apps')];
    expect(visibleWidgets(layout, only('apps')).map((x) => x.id)).toEqual(['b', 'c']);
  });
});

describe('layout edits', () => {
  it('adds a widget with its default size and an empty content', () => {
    const [note] = addWidget([], widgetKind('note')!, 'n1');
    expect(note).toEqual({ id: 'n1', type: 'note', size: 'medium', config: { text: '' } });
  });

  it('stops adding at the limit', () => {
    const full = Array.from({ length: MAX_HOME_WIDGETS }, (_, i) => w(`w${i}`));
    expect(addWidget(full, widgetKind('clock')!)).toBe(full);
  });

  it('removes and resizes', () => {
    const layout = [w('a'), w('b'), w('c')];
    expect(removeWidget(layout, 'b').map((x) => x.id)).toEqual(['a', 'c']);
    expect(updateWidget(layout, 'b', { size: 'large' })[1].size).toBe('large');
  });
});

describe('the desk grid', () => {
  const at = (id: string, x: number, y: number, size: HomeWidget['size'] = 'small'): HomeWidget => ({
    ...w(id),
    size,
    x,
    y,
  });
  const cells = (layout: HomeWidget[], columns: number) =>
    placeWidgets(layout, columns).map((x) => [x.id, x.x, x.y]);

  it('counts the cells that fit, never fewer than the widest widget', () => {
    expect(deskCells(1100)).toBe(6);
    expect(deskCells(100)).toBe(2);
  });

  it('keeps a dragged widget on its cell and puts the others from the right edge down', () => {
    expect(cells([at('a', 0, 0), w('b'), { ...w('c'), size: 'medium' }], 6)).toEqual([
      ['a', 0, 0],
      ['b', 5, 0],
      ['c', 3, 0],
    ]);
  });

  it('pulls a widget left on a narrower desk, and moves one that would cover another', () => {
    expect(cells([at('a', 9, 0, 'medium')], 4)).toEqual([['a', 2, 0]]);
    expect(cells([at('a', 0, 0, 'large'), at('b', 1, 1)], 4)).toEqual([
      ['a', 0, 0],
      ['b', 3, 0],
    ]);
  });

  it('drops a widget on a free cell, and refuses a taken cell or one off the grid', () => {
    const layout = [at('a', 0, 0), at('b', 2, 0)];
    const moved = dropWidget(layout, 'a', 4, 3, 6);
    expect(moved.map((x) => [x.id, x.x, x.y])).toEqual([
      ['a', 4, 3],
      ['b', 2, 0],
    ]);
    expect(dropWidget(layout, 'a', 2, 0, 6)).toBe(layout);
    expect(canDropWidget(layout, 'a', 6, 0, 6)).toBe(false);
    expect(canDropWidget(layout, 'a', -1, 0, 6)).toBe(false);
  });
});

describe('links', () => {
  it('accepts http(s) addresses only', () => {
    expect(isHttpUrl('https://frv.example/a')).toBe(true);
    expect(isHttpUrl('javascript:alert(1)')).toBe(false);
    expect(isHttpUrl('frv.example')).toBe(false);
  });

  it('shows the label, else the host', () => {
    expect(linkLabel({ label: ' Site ', url: 'https://a.example/x' })).toBe('Site');
    expect(linkLabel({ label: '', url: 'https://a.example/x' })).toBe('a.example');
  });
});
