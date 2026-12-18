import { describe, expect, it } from 'vitest';

import {
  HOME_WIDGET_CATALOG,
  MAX_HOME_WIDGETS,
  addWidget,
  availableWidgetKinds,
  isHttpUrl,
  linkLabel,
  moveWidget,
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

  it('removes, resizes and moves', () => {
    const layout = [w('a'), w('b'), w('c')];
    expect(removeWidget(layout, 'b').map((x) => x.id)).toEqual(['a', 'c']);
    expect(updateWidget(layout, 'b', { size: 'large' })[1].size).toBe('large');
    expect(moveWidget(layout, 'c', { targetId: 'a' }).map((x) => x.id)).toEqual(['c', 'a', 'b']);
    expect(moveWidget(layout, 'a', { offset: 1 }).map((x) => x.id)).toEqual(['b', 'a', 'c']);
    expect(moveWidget(layout, 'a', { offset: -1 })).toBe(layout);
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
