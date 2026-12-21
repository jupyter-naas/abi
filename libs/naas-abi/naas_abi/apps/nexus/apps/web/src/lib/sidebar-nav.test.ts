import { describe, expect, it } from 'vitest';

import {
  DEFAULT_NAV_ORDER,
  insertIndexFromPoint,
  layoutDockNav,
  mergeNavOrder,
  moveNavItem,
  shiftForReorder,
  type NavSectionId,
} from './sidebar-nav';

describe('mergeNavOrder', () => {
  it('returns the catalog when nothing is persisted', () => {
    expect(mergeNavOrder(undefined)).toEqual([...DEFAULT_NAV_ORDER]);
  });

  it('keeps a custom order and inserts new catalog ids at catalog position', () => {
    const persisted: NavSectionId[] = ['files', 'apps', 'chat'];
    const merged = mergeNavOrder(persisted);
    expect(merged.slice(0, 2)).toEqual(['home', 'search']);
    expect(merged.filter((id) => persisted.includes(id))).toEqual(['files', 'apps', 'chat']);
    expect(merged).toContain('marketplace');
    expect(merged).not.toContain('lab');
    expect(new Set(merged)).toEqual(new Set(DEFAULT_NAV_ORDER));
  });

  it('drops unknown and duplicate ids, including retired lab', () => {
    const persisted = ['apps', 'apps', 'not-a-section', 'lab'];
    const merged = mergeNavOrder(persisted);
    expect(merged.filter((id) => id === 'apps')).toHaveLength(1);
    expect(merged.slice(0, 6)).toEqual(['home', 'search', 'chat', 'agent-sessions', 'work', 'apps']);
    expect(merged).not.toContain('lab');
  });

  it('puts search right after home', () => {
    expect(DEFAULT_NAV_ORDER.slice(0, 2)).toEqual(['home', 'search']);
  });

  it('moves search up in an order that is still the previous default', () => {
    const previous = ['home', 'apps', 'files', 'chat', 'search', 'maps', 'ontology', 'graph', 'datasets', 'slides', 'documents', 'sheets', 'code', 'marketplace'];
    expect(mergeNavOrder(previous)).toEqual([...DEFAULT_NAV_ORDER]);
  });

  it('leaves a customised order where the user put search', () => {
    const custom = ['home', 'chat', 'apps', 'files', 'search', 'maps', 'ontology', 'graph', 'datasets', 'slides', 'documents', 'sheets', 'code', 'marketplace'];
    // Orchestrations, Vectors, Agent sessions and Work, new since, come after their catalog
    // predecessors (Maps, Datasets, Chat, Agent sessions).
    const merged = mergeNavOrder(custom);
    expect(
      merged.filter((id) => id !== 'orchestrations' && id !== 'vectors' && id !== 'agent-sessions' && id !== 'work'),
    ).toEqual(custom);
    expect(merged.indexOf('orchestrations')).toBe(merged.indexOf('maps') + 1);
    expect(merged.indexOf('agent-sessions')).toBe(merged.indexOf('chat') + 1);
    expect(merged.indexOf('work')).toBe(merged.indexOf('agent-sessions') + 1);
    expect(merged.indexOf('vectors')).toBe(merged.indexOf('datasets') + 1);
  });

  it('follows the new default when the saved order is the one before Orchestrations', () => {
    const beforeOrchestrations = ['home', 'search', 'apps', 'files', 'chat', 'tasks', 'maps', 'ontology', 'graph', 'datasets', 'slides', 'documents', 'sheets', 'code', 'marketplace'];
    expect(mergeNavOrder(beforeOrchestrations)).toEqual([...DEFAULT_NAV_ORDER]);
  });

  it('follows the new default when the saved order is the one before Tasks', () => {
    const beforeTasks = ['home', 'search', 'apps', 'files', 'chat', 'maps', 'ontology', 'graph', 'datasets', 'slides', 'documents', 'sheets', 'code', 'marketplace'];
    expect(mergeNavOrder(beforeTasks)).toEqual([...DEFAULT_NAV_ORDER]);
  });

  it('follows the new default when the saved order is the one with Board after Sheets', () => {
    const boardAfterSheets = ['home', 'search', 'apps', 'files', 'chat', 'maps', 'ontology', 'graph', 'datasets', 'slides', 'documents', 'sheets', 'board', 'code', 'marketplace'];
    expect(mergeNavOrder(boardAfterSheets)).toEqual([...DEFAULT_NAV_ORDER]);
  });

  it('slots a new section into a customised order after its catalog predecessor', () => {
    const custom = ['home', 'chat', 'apps', 'files', 'search', 'maps', 'ontology', 'graph', 'datasets', 'slides', 'documents', 'sheets', 'code', 'marketplace'];
    const merged = mergeNavOrder(custom);
    expect(merged.indexOf('vectors')).toBe(merged.indexOf('datasets') + 1);
    expect(merged.indexOf('agent-sessions')).toBe(merged.indexOf('chat') + 1);
    expect(merged.indexOf('work')).toBe(merged.indexOf('agent-sessions') + 1);
    expect(
      merged.filter((id) => id !== 'work' && id !== 'orchestrations' && id !== 'vectors' && id !== 'agent-sessions'),
    ).toEqual(custom);
  });

  it('drops the retired Tasks section from a saved order and keeps the rest of it', () => {
    const custom = ['home', 'chat', 'tasks', 'apps', 'files', 'search', 'maps', 'ontology', 'graph', 'datasets', 'vectors', 'slides', 'documents', 'sheets', 'orchestrations', 'code', 'marketplace'];
    const merged = mergeNavOrder(custom);
    expect(DEFAULT_NAV_ORDER as readonly string[]).not.toContain('tasks');
    expect(merged).not.toContain('tasks');
    expect(merged.filter((id) => id !== 'agent-sessions' && id !== 'work')).toEqual(custom.filter((id) => id !== 'tasks'));
  });

  it('follows the default when the saved order is the one with Agent sessions and Tasks', () => {
    const withAgentSessionsAndTasks = ['home', 'search', 'apps', 'files', 'chat', 'agent-sessions', 'tasks', 'maps', 'ontology', 'graph', 'datasets', 'vectors', 'slides', 'documents', 'sheets', 'orchestrations', 'code', 'marketplace'];
    expect(mergeNavOrder(withAgentSessionsAndTasks)).toEqual([...DEFAULT_NAV_ORDER]);
  });

  it('follows the new default when the saved order is the one before Vectors', () => {
    const beforeVectors = ['home', 'search', 'apps', 'files', 'chat', 'tasks', 'maps', 'ontology', 'graph', 'datasets', 'slides', 'documents', 'sheets', 'orchestrations', 'code', 'marketplace'];
    expect(mergeNavOrder(beforeVectors)).toEqual([...DEFAULT_NAV_ORDER]);
  });

  it('puts agent sessions right after chat', () => {
    expect(DEFAULT_NAV_ORDER.indexOf('agent-sessions')).toBe(DEFAULT_NAV_ORDER.indexOf('chat') + 1);
  });

  it('follows the new default when the saved order is the one before Agent sessions', () => {
    const beforeAgentSessions = ['home', 'search', 'apps', 'files', 'chat', 'tasks', 'maps', 'ontology', 'graph', 'datasets', 'vectors', 'slides', 'documents', 'sheets', 'orchestrations', 'code', 'marketplace'];
    expect(mergeNavOrder(beforeAgentSessions)).toEqual([...DEFAULT_NAV_ORDER]);
  });

  it('keeps a customised order and slots agent sessions after chat', () => {
    const custom = ['home', 'search', 'apps', 'files', 'maps', 'chat', 'ontology', 'graph', 'datasets', 'vectors', 'slides', 'documents', 'sheets', 'orchestrations', 'code', 'marketplace'];
    const merged = mergeNavOrder(custom);
    expect(merged.filter((id) => id !== 'agent-sessions' && id !== 'work')).toEqual(custom);
    expect(merged.indexOf('agent-sessions')).toBe(merged.indexOf('chat') + 1);
  });

  it('puts work right after agent sessions', () => {
    expect(DEFAULT_NAV_ORDER.indexOf('work')).toBe(DEFAULT_NAV_ORDER.indexOf('agent-sessions') + 1);
  });

  it('keeps a customised order and slots work after agent sessions', () => {
    const custom = ['home', 'chat', 'agent-sessions', 'search', 'apps', 'files', 'maps', 'ontology', 'graph', 'datasets', 'vectors', 'slides', 'documents', 'sheets', 'orchestrations', 'code', 'marketplace'];
    const merged = mergeNavOrder(custom);
    expect(merged.filter((id) => id !== 'work')).toEqual(custom);
    expect(merged.indexOf('work')).toBe(merged.indexOf('agent-sessions') + 1);
  });

  it('keeps a saved order that already holds work where the user put it', () => {
    const custom = [...DEFAULT_NAV_ORDER.filter((id) => id !== 'work'), 'work'];
    expect(mergeNavOrder(custom)).toEqual(custom);
  });

  it('puts vectors right after datasets', () => {
    expect(DEFAULT_NAV_ORDER.indexOf('vectors')).toBe(DEFAULT_NAV_ORDER.indexOf('datasets') + 1);
  });

  it('groups the default by kind: base, artifacts, data, other', () => {
    expect([...DEFAULT_NAV_ORDER]).toEqual([
      'home', 'search', 'chat', 'agent-sessions', 'work',
      'apps', 'slides', 'documents', 'sheets',
      'files', 'datasets', 'vectors', 'ontology', 'graph', 'maps',
      'orchestrations', 'code', 'marketplace',
    ]);
  });

  it('follows the grouped default when the saved order is the one before it', () => {
    const beforeGroups = ['home', 'search', 'apps', 'files', 'chat', 'tasks', 'maps', 'ontology', 'graph', 'datasets', 'vectors', 'slides', 'documents', 'sheets', 'orchestrations', 'code', 'marketplace'];
    expect(mergeNavOrder(beforeGroups)).toEqual([...DEFAULT_NAV_ORDER]);
  });

  it('keeps a customised order through the regrouping', () => {
    const custom = ['home', 'chat', 'search', 'apps', 'files', 'agent-sessions', 'work', 'maps', 'ontology', 'graph', 'datasets', 'vectors', 'slides', 'documents', 'sheets', 'orchestrations', 'code', 'marketplace'];
    expect(mergeNavOrder(custom)).toEqual(custom);
  });

  it('follows the grouped default when the saved order is the work platform\'s one before it', () => {
    const workPlatform = ['home', 'search', 'apps', 'files', 'chat', 'agent-sessions', 'work', 'maps', 'ontology', 'graph', 'datasets', 'vectors', 'slides', 'documents', 'sheets', 'orchestrations', 'code', 'marketplace'];
    expect(mergeNavOrder(workPlatform)).toEqual([...DEFAULT_NAV_ORDER]);
  });
});

describe('moveNavItem', () => {
  const order: NavSectionId[] = ['apps', 'slides', 'files'];

  it('moves the first item to the end', () => {
    expect(moveNavItem(order, 'apps', 3)).toEqual(['slides', 'files', 'apps']);
  });

  it('moves the last item to the front', () => {
    expect(moveNavItem(order, 'files', 0)).toEqual(['files', 'apps', 'slides']);
  });

  it('is a no-op when the slot is the item itself', () => {
    expect(moveNavItem(order, 'slides', 1)).toEqual(order);
    expect(moveNavItem(order, 'slides', 2)).toEqual(order);
  });

  it('ignores ids that are not in the list', () => {
    expect(moveNavItem(order, 'chat', 0)).toEqual(order);
  });
});

describe('insertIndexFromPoint', () => {
  const origins = [0, 40, 80];
  const sizes = [40, 40, 40];

  it('hits the first slot before the first midpoint', () => {
    expect(insertIndexFromPoint(origins, sizes, 10)).toBe(0);
  });

  it('hits the next slot after a midpoint', () => {
    expect(insertIndexFromPoint(origins, sizes, 21)).toBe(1);
  });

  it('hits the end past the last midpoint', () => {
    expect(insertIndexFromPoint(origins, sizes, 110)).toBe(3);
  });
});

describe('shiftForReorder', () => {
  it('slides items up when dragging down', () => {
    expect(shiftForReorder(0, 1, 3)).toBe(0);
    expect(shiftForReorder(1, 1, 3)).toBe(0);
    expect(shiftForReorder(2, 1, 3)).toBe(-1);
    expect(shiftForReorder(3, 1, 3)).toBe(0);
  });

  it('slides items down when dragging up', () => {
    expect(shiftForReorder(0, 3, 0)).toBe(1);
    expect(shiftForReorder(1, 3, 0)).toBe(1);
    expect(shiftForReorder(2, 3, 0)).toBe(1);
    expect(shiftForReorder(3, 3, 0)).toBe(0);
  });

  it('does not slide on a no-op drop', () => {
    expect(shiftForReorder(0, 1, 1)).toBe(0);
    expect(shiftForReorder(2, 1, 2)).toBe(0);
  });
});

describe('layoutDockNav', () => {
  const item = 40;
  const pad = 24;
  const count = 13;

  it('keeps the loose gap when every icon fits', () => {
    expect(layoutDockNav(800, count, item, pad)).toEqual({
      gap: 4,
      visibleCount: count,
      overflow: false,
      scroll: false,
    });
  });

  it('packs the gap before hiding any icon', () => {
    // Loose needs 592px. Gap 2 needs 568. Packed needs 544.
    expect(layoutDockNav(570, count, item, pad).gap).toBe(2);
    expect(layoutDockNav(570, count, item, pad).overflow).toBe(false);
    expect(layoutDockNav(550, count, item, pad)).toMatchObject({
      gap: 0,
      visibleCount: count,
      overflow: false,
    });
  });

  it('moves the icons that do not fit into a More slot', () => {
    // 500px holds 11 packed slots. One is More, so 10 stay on the rail.
    expect(layoutDockNav(500, count, item, pad)).toEqual({
      gap: 0,
      visibleCount: 10,
      overflow: true,
      scroll: false,
    });
  });

  it('scrolls full-size icons when the rail is shorter than one button', () => {
    expect(layoutDockNav(50, count, item, pad)).toMatchObject({
      visibleCount: count,
      overflow: false,
      scroll: true,
    });
  });

  it('shows everything before the rail has been measured', () => {
    expect(layoutDockNav(Number.POSITIVE_INFINITY, count, item, pad).visibleCount).toBe(count);
    expect(layoutDockNav(0, 0, item, pad).visibleCount).toBe(0);
  });

  describe('with a cap (the tablet dock)', () => {
    it('keeps the first icons and moves the rest into More, even when all would fit', () => {
      expect(layoutDockNav(800, count, item, pad, 9)).toEqual({
        gap: 4,
        visibleCount: 9,
        overflow: true,
        scroll: false,
      });
      expect(layoutDockNav(Number.POSITIVE_INFINITY, count, item, pad, 9)).toMatchObject({
        visibleCount: 9,
        overflow: true,
      });
    });

    it('still fits the capped icons to a short rail', () => {
      // 400px holds 9 packed slots: 8 icons and More.
      expect(layoutDockNav(400, count, item, pad, 9)).toEqual({
        gap: 0,
        visibleCount: 8,
        overflow: true,
        scroll: false,
      });
    });

    it('changes nothing when the icons are within the cap', () => {
      expect(layoutDockNav(800, count, item, pad, count)).toEqual(layoutDockNav(800, count, item, pad));
    });
  });
});
