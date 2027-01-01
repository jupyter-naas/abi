import { describe, expect, it } from 'vitest';
import type { WorkflowColumn, WorkflowEdge } from './types';
import type { WorkflowGraph } from './workflow-graph';
import { NODE_HEIGHT, PER_ROW, boxOf, cellOf, dropIndex, initialViewport, layoutOf, linkKey, pathOf, previewOrder, type Box, type GraphLayout, type Point } from './workflow-layout';

const edge = (from: string, to: string): WorkflowEdge => ({ from, to, by: 'agents', note: false, approves: false, limit: null });

function graphWith(count: number, links: (from: number, to: number) => boolean): WorkflowGraph {
  const ids = Array.from({ length: count }, (_, n) => `s${n}`);
  return {
    name: 'W',
    columns: ids.map((id) => ({ id, label: id, agents: [], lands: false, final: false, split: false, landing_refusal_limit: 3, pull_request: false, incoming: false }) as WorkflowColumn),
    edges: ids.flatMap((from, a) => ids.flatMap((to, b) => (a !== b && links(a, b) ? [edge(from, to)] : []))),
    send_back_limit: 5,
    subtasks: null,
    go: null,
    final_review: null,
    start: null,
    default: false,
  };
}

const pieces = (points: Point[]) => points.slice(1).map((b, n) => [points[n], b] as const);
/** Whether the piece goes through the inside of the box (its border is where a line may end). */
const crosses = ([a, b]: readonly [Point, Point], box: Box) =>
  Math.max(a.x, b.x) > box.left && Math.min(a.x, b.x) < box.right && Math.max(a.y, b.y) > box.top && Math.min(a.y, b.y) < box.bottom;
const linesOf = (layout: GraphLayout) => [...layout.links.map((link) => link.points), ...layout.trunks.flatMap((trunk) => trunk.lines)];

const COUNTS = [1, 4, 5, 8, 15];
const standard = (a: number, b: number) => b === a + 1 || (b === 3 && a > 3);
const LINKS: [string, (a: number, b: number) => boolean][] = [
  ['only the next one', (a, b) => b === a + 1],
  ['the next one, and back to the fourth', standard],
  ['back to the first', (a, b) => b === a + 1 || b === 0],
  ['each to each', () => true],
];

describe('the layout of the graph', () => {
  it('puts four stages in a row, each row the other way', () => {
    expect([0, 1, 3, 4, 7, 8].map(cellOf)).toEqual([
      { row: 0, place: 0 }, { row: 0, place: 1 }, { row: 0, place: 3 },
      { row: 1, place: 3 }, { row: 1, place: 0 }, { row: 2, place: 0 },
    ]);
    for (const [count, rows] of [[1, 1], [4, 1], [5, 2], [8, 2], [15, 4]]) {
      const tops = new Set([...layoutOf(graphWith(count, standard)).stages.values()].map((box) => box.top));
      expect(tops.size).toBe(rows);
    }
  });

  for (const count of COUNTS) {
    for (const [name, links] of LINKS) {
      it(`draws no line through a stage: ${count} stages, ${name}`, () => {
        const graph = graphWith(count, links);
        const layout = layoutOf(graph);
        expect(layout.links).toHaveLength(graph.edges.length);
        const boxes = [...layout.stages];
        for (const line of linesOf(layout)) {
          for (const piece of pieces(line)) {
            expect(piece[0].x === piece[1].x || piece[0].y === piece[1].y).toBe(true);
            for (const [id, box] of boxes) expect(crosses(piece, box), `${pathOf(line)} through ${id}`).toBe(false);
          }
        }
        // Each line starts and ends on the border of its stages.
        const on = (p: Point, box: Box) =>
          p.x >= box.left && p.x <= box.right && p.y >= box.top && p.y <= box.bottom && (p.x === box.left || p.x === box.right || p.y === box.top || p.y === box.bottom);
        for (const link of layout.links) {
          expect(on(link.points[0], layout.stages.get(link.from)!)).toBe(true);
          expect(on(link.points[link.points.length - 1], layout.stages.get(link.to)!)).toBe(true);
        }
        // No words on a stage, and all of it in the bounds.
        for (const { label } of [...layout.links, ...layout.trunks]) {
          if (label.place !== 'on') continue;
          for (const [, box] of boxes) expect(label.y + 10 > box.top && label.y - 10 < box.bottom).toBe(false);
        }
        for (const p of linesOf(layout).flat()) {
          expect(p.x >= layout.bounds.left && p.x <= layout.bounds.right && p.y >= layout.bounds.top && p.y <= layout.bounds.bottom).toBe(true);
        }
      });
    }
  }

  it('gives two lanes of one corridor their own height, so no words stand on others', () => {
    const layout = layoutOf(graphWith(8, () => true));
    const words = [...layout.links.filter((link) => !link.trunk), ...layout.trunks].map((each) => each.label).filter((label) => label.place === 'on');
    expect(new Set(words.map((label) => label.y)).size).toBe(words.length);
  });

  it('lets the links back to one stage share the lane and the arrow, and each keeps a part of its own', () => {
    const layout = layoutOf(graphWith(8, standard));
    expect(layout.trunks).toHaveLength(1);
    const [trunk] = layout.trunks;
    expect(trunk.links.map(linkKey)).toEqual(['s4->s3', 's5->s3', 's6->s3', 's7->s3']);
    const back = layout.links.filter((link) => link.backward);
    expect(back.every((link) => link.trunk === 's3' && link.own.length === 2)).toBe(true);
    // Their own parts are apart; the whole line of each ends at the one arrow.
    expect(new Set(back.map((link) => pathOf(link.own))).size).toBe(4);
    expect(new Set(back.map((link) => pathOf(link.points.slice(-2)))).size).toBe(1);
    // A link back that is alone has the whole line.
    const alone = layoutOf(graphWith(4, (a, b) => b === a + 1 || (a === 2 && b === 0)));
    expect(alone.trunks).toEqual([]);
    expect(alone.links.find((link) => link.backward)).toMatchObject({ trunk: null, own: alone.links.find((link) => link.backward)!.points });
  });

  it('draws a shared piece one time', () => {
    for (const trunk of layoutOf(graphWith(15, standard)).trunks) {
      const seen: string[] = [];
      for (const [a, b] of trunk.lines.flatMap(pieces)) {
        const flat = a.y === b.y;
        const from = flat ? Math.min(a.x, b.x) : Math.min(a.y, b.y);
        const to = flat ? Math.max(a.x, b.x) : Math.max(a.y, b.y);
        for (let at = from; at < to; at++) seen.push(flat ? `${at},${a.y}-` : `${a.x},${at}|`);
      }
      expect(new Set(seen).size).toBe(seen.length);
    }
  });

  it('leaves out a link that names no stage of the draft', () => {
    const graph = graphWith(2, () => false);
    expect(layoutOf({ ...graph, edges: [edge('s0', 'gone')] }).links).toEqual([]);
    expect(layoutOf({ ...graph, columns: [] }).stages.size).toBe(0);
  });
});

describe('a drag and the view', () => {
  it('drops a stage at the nearest place, in the order of the rows', () => {
    for (const count of COUNTS) {
      const layout = layoutOf(graphWith(count, standard));
      [...layout.stages.values()].forEach((box, index) => expect(dropIndex(layout, box.left + 20, box.top - 15)).toBe(index));
    }
    const layout = layoutOf(graphWith(5, standard));
    // The second row has one stage, at its right end: a place with no stage is the last one.
    expect(dropIndex(layout, 0, 1000)).toBe(4);
    expect(dropIndex(layout, -500, -500)).toBe(0);
  });

  it('previews the order of a drop', () => {
    const graph = graphWith(4, standard);
    expect(previewOrder(graph, { id: 's0', index: 2 }).map((c) => c.id)).toEqual(['s1', 's2', 's0', 's3']);
    expect(previewOrder(graph, null)).toBe(graph.columns);
    expect(previewOrder(graph, { id: 'gone', index: 2 })).toBe(graph.columns);
  });

  it('shows all of it when it fits at a readable size, else its first stage', () => {
    const layout = layoutOf(graphWith(8, standard));
    const wide = layout.bounds.right - layout.bounds.left;
    expect(initialViewport(layout, 2000, 1000)).toMatchObject({ zoom: 1, x: (2000 - wide) / 2 - layout.bounds.left });
    const small = initialViewport(layout, 300, 300);
    expect(small.zoom).toBe(0.75);
    expect(small.x + layout.bounds.left * small.zoom).toBe(32);
  });

  it('gives the box of a stage and of the words of a link', () => {
    const layout = layoutOf(graphWith(PER_ROW + 1, standard));
    const box = boxOf(layout, { kind: 'column', id: 's4' })!;
    expect(box.bottom - box.top).toBe(NODE_HEIGHT);
    const words = boxOf(layout, { kind: 'edge', from: 's4', to: 's3' })!;
    expect(words.top).toBeGreaterThan(layout.stages.get('s3')!.bottom);
    expect(words.bottom).toBeLessThan(layout.stages.get('s4')!.top);
    expect(boxOf(layout, { kind: 'column', id: 'gone' })).toBeNull();
    expect(boxOf(layout, { kind: 'edge', from: 's0', to: 'gone' })).toBeNull();
  });
});
