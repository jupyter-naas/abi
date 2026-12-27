import { describe, expect, it } from 'vitest';

import {
  HOME_WIDGET_CATALOG,
  MAX_HOME_WIDGETS,
  addWidget,
  availableWidgetKinds,
  isHttpUrl,
  linkLabel,
  canDropWidget,
  cellsUnder,
  clampToDesk,
  deskCells,
  deskPitch,
  deskRows,
  DESK_CELL,
  DESK_PITCH,
  MAX_DESK_CELL,
  nearestCell,
  dropWidget,
  placeIcons,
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
    expect(deskCells(1100)).toBe(9);
    expect(deskCells(100)).toBe(4);
  });

  it('keeps a dragged widget on its cell and puts the others from the right edge down', () => {
    // small 2x2, medium 4x2
    expect(cells([at('a', 0, 0), w('b'), { ...w('c'), size: 'medium' }], 10)).toEqual([
      ['a', 0, 0],
      ['b', 8, 0],
      ['c', 4, 0],
    ]);
  });

  it('pulls a widget left on a narrower desk, and moves one that would cover another', () => {
    expect(cells([at('a', 9, 0, 'medium')], 8)).toEqual([['a', 4, 0]]);
    expect(cells([at('a', 0, 0, 'large'), at('b', 1, 1)], 8)).toEqual([
      ['a', 0, 0],
      ['b', 6, 0],
    ]);
  });

  it('drops a widget on free cells, and refuses taken cells or cells off the grid', () => {
    const layout = [at('a', 0, 0), at('b', 2, 0)];
    expect(dropWidget(layout, 'a', 4, 3, 8).map((x) => [x.id, x.x, x.y])).toEqual([
      ['a', 4, 3],
      ['b', 2, 0],
    ]);
    expect(dropWidget(layout, 'a', 1, 0, 8)).toBe(layout);
    expect(canDropWidget(layout, 'a', 7, 0, 8)).toBe(false);
    expect(canDropWidget(layout, 'a', -1, 0, 8)).toBe(false);
  });

  it('puts the icons row by row in the cells the widgets leave free', () => {
    const widgets = placeWidgets([at('a', 1, 0)], 4);
    expect(placeIcons(5, widgets, 4)).toEqual([
      { x: 0, y: 0 },
      { x: 3, y: 0 },
      { x: 0, y: 1 },
      { x: 3, y: 1 },
      { x: 0, y: 2 },
    ]);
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

describe('clampToDesk', () => {
  const P = DESK_PITCH;

  it('leaves a card inside the desk where the pointer puts it', () => {
    expect(clampToDesk(1.4 * P, 2.6 * P, 'small', 10, 8)).toEqual({ start: 1.4 * P, top: 2.6 * P });
  });

  it('stops a card at the top and left edges', () => {
    expect(clampToDesk(-300, -50, 'medium', 10, 8)).toEqual({ start: 0, top: 0 });
  });

  it('stops a card at the right and bottom edges, by its size', () => {
    expect(clampToDesk(99 * P, 99 * P, 'small', 10, 8)).toEqual({ start: 8 * P, top: 6 * P });
    expect(clampToDesk(99 * P, 99 * P, 'large', 10, 8)).toEqual({ start: 6 * P, top: 4 * P });
  });

  it('keeps a card in the first row and column of a desk smaller than it', () => {
    expect(clampToDesk(3 * P, 3 * P, 'large', 2, 1)).toEqual({ start: 0, top: 0 });
  });

  it('never goes below the last row a widget may start on', () => {
    expect(clampToDesk(0, 999 * P, 'small', 10, 500).top).toBe(MAX_DESK_CELL * P);
  });

  it('lands on the nearest cell, which is always a valid drop on an empty desk', () => {
    const { start, top } = clampToDesk(42 * P, -3 * P, 'medium', 10, 8);
    const cell = nearestCell(start, top);
    expect(cell).toEqual({ x: 6, y: 0 });
    const widget: HomeWidget = { id: 'a', type: 'note', size: 'medium', config: {} };
    expect(canDropWidget([widget], 'a', cell.x, cell.y, 10)).toBe(true);
  });
});

describe('nearestCell', () => {
  it('rounds to the closest cell', () => {
    expect(nearestCell(1.49 * DESK_PITCH, 1.51 * DESK_PITCH)).toEqual({ x: 1, y: 2 });
  });
});

describe('deskRows', () => {
  it('counts the rows that fit, at least one', () => {
    expect(deskRows(0)).toBe(1);
    expect(deskRows(5 * DESK_PITCH - 16)).toBe(5);
  });
});

describe('cellsUnder', () => {
  const P = DESK_PITCH;

  it('covers every cell a rectangle touches, even partly', () => {
    // Add widgets and chat in the corner: from the middle of column 9 to past column 10.
    expect(cellsUnder(9 * P + 40, 6 * P + 40, 150, 44)).toEqual({ x: 9, y: 6, w: 2, h: 1 });
  });

  it('ignores the gap between cells', () => {
    expect(cellsUnder(DESK_CELL + 2, 0, 10, 10)).toBeNull();
  });

  it('starts at the first cell for a rectangle above or left of the grid', () => {
    expect(cellsUnder(-50, -50, 60, 60)).toEqual({ x: 0, y: 0, w: 1, h: 1 });
    expect(cellsUnder(-50, -50, 20, 20)).toBeNull();
  });
});

describe('dropWidget with blocked cells', () => {
  const clock: HomeWidget = { id: 'a', type: 'clock', size: 'small', config: {}, x: 0, y: 0 };
  const corner = { x: 9, y: 6, w: 2, h: 1 };

  it('refuses a drop over a cell under a floating button', () => {
    expect(canDropWidget([clock], 'a', 8, 5, 11, [corner])).toBe(false);
    expect(dropWidget([clock], 'a', 9, 5, 11, [corner])).toEqual([clock]);
  });

  it('allows a drop next to it', () => {
    expect(canDropWidget([clock], 'a', 7, 5, 11, [corner])).toBe(true);
    expect(canDropWidget([clock], 'a', 9, 4, 11, [corner])).toBe(true);
  });
});

describe('deskPitch', () => {
  it('stretches the columns that fit so the last one reaches the right edge', () => {
    // 1440 px window: 1317 px of desk, 11 columns of 112 px leave 101 px on the right.
    const pitch = deskPitch(1317);
    expect(deskCells(1317)).toBe(11);
    expect(11 * pitch - 16).toBeLessThanOrEqual(1317);
    expect(11 * pitch - 16).toBeGreaterThan(1315);
  });

  it('never shrinks the cells below their size', () => {
    expect(deskPitch(100)).toBe(DESK_PITCH);
    expect(deskPitch(4 * DESK_PITCH - 16 + 1)).toBe(DESK_PITCH);
  });

  it('fills every desktop width, from narrow to wide', () => {
    for (let px = 600; px <= 2600; px += 37) {
      const columns = deskCells(px);
      const used = columns * deskPitch(px) - 16;
      expect(used).toBeLessThanOrEqual(px);
      expect(px - used).toBeLessThanOrEqual(1);
    }
  });
});

describe('a stretched grid', () => {
  const P = deskPitch(1317);

  it('stops a card on the last column and lands it there', () => {
    const { start, top } = clampToDesk(99 * P, 0, 'small', 11, 7, P);
    expect(start).toBe(9 * P);
    expect(nearestCell(start, top, P)).toEqual({ x: 9, y: 0 });
  });

  it('counts the rows and the cells under a rectangle with the same pitch', () => {
    expect(deskRows(7 * P - 16, P)).toBe(7);
    expect(cellsUnder(10 * P + 4, 6 * P + 4, 20, 20, P)).toEqual({ x: 10, y: 6, w: 1, h: 1 });
    expect(cellsUnder(P - 10, 0, 5, 5, P)).toBeNull();
  });
});
