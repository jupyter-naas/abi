import type { Edge, Network } from 'vis-network/standalone';
import type { SidesFor } from './bfo-edge-rules';
import { placeLabels, type PlacedLabel } from './edge-labels';
import { routeEdges, type Room } from './orthogonal-grid-route';
import { orthogonalRoute, parallelLanes, routeDistance, routeLabel, type Box, type Point } from './orthogonal-route';

export type RoutedEdge = { id: string; source: string; target: string; style: Edge };
type DrawnEdge = RoutedEdge & { points: Point[]; labelBox?: Box };
/**
 * ``sidesFor``: the BFO zone layout's edge rules. When set, every connector is
 * routed together on the corridor grid, on the sides the rules give, and the
 * labels are placed together so none covers another or a card; ``room`` is the
 * margin the layout left for the connectors outside the cards, ``frame`` the
 * box the drawing is fitted to, which labels keep inside.
 */
type State = {
  edges: RoutedEdge[]; selected: string[]; direction?: 'LR' | 'TD'; sidesFor?: SidesFor | null; room?: Room; frame?: Box | null;
  /** The selected node: its connectors are drawn moving, the others fade and drop their labels. */
  focus?: string | null;
};

const LINE_GAP = 3; // between two lines of a label
const PLACE_LIMIT = 150; // connectors past which labels keep the quick spot beside their longest run

/** The text of an edge's label, its font size and face. */
function labelFont(style: Edge) {
  const font = typeof style.font === 'object' ? style.font : {};
  return { font, size: font.size || 10, face: font.face || 'Inter, system-ui, sans-serif' };
}

/** Use public canvas events, so the existing network retains layout, focus and node inspection. */
export function installOrthogonalEdges(network: Network, container: HTMLElement, read: () => State) {
  let drawn: DrawnEdge[] = [], hovered: string | null = null, geometryKey = '';
  let previousEdges: RoutedEdge[] | undefined;
  let lanes = new Map<string, { lane: number; laneCount: number }>();
  let previousSides: SidesFor | null | undefined;
  let placed = new Map<string, PlacedLabel>();
  // While a card is dragged, its connectors are routed one by one, which is fast;
  // the whole grid is routed again once it is dropped.
  let dragging = false;
  const canvas = container.querySelector('canvas');
  const originalCursor = canvas?.style.cursor || '';

  function hitTest(point: Point) {
    const tolerance = 6 / Math.max(network.getScale(), 0.05);
    let nearest = tolerance, id: string | null = null;
    for (const edge of drawn) {
      const box = edge.labelBox;
      if (box && point.x >= box.left && point.x <= box.right && point.y >= box.top && point.y <= box.bottom) return edge.id;
      const distance = routeDistance(point, edge.points);
      if (distance <= nearest) { nearest = distance; id = edge.id; }
    }
    return id;
  }

  function draw(ctx: CanvasRenderingContext2D) {
    const { edges, selected, direction, sidesFor, room, frame, focus } = read();
    if (edges !== previousEdges) { lanes = parallelLanes(edges); previousEdges = edges; geometryKey = ''; }
    if (sidesFor !== previousSides) { previousSides = sidesFor; geometryKey = ''; }
    const positions = network.getPositions();
    const boxes = new Map<string, Box>();
    for (const [id, point] of Object.entries(positions)) {
      const box = network.getBoundingBox(id);
      // Bounding boxes are updated when nodes draw. Translate the previous size
      // to the current position so connections follow dragging in this same frame.
      const halfWidth = Math.max(1, (box.right - box.left) / 2), halfHeight = Math.max(1, (box.bottom - box.top) / 2);
      if (!Number.isFinite(halfWidth + halfHeight + point.x + point.y)) continue;
      boxes.set(id, { left: point.x - halfWidth, right: point.x + halfWidth, top: point.y - halfHeight, bottom: point.y + halfHeight });
    }
    const key = JSON.stringify([direction, dragging, room, frame, [...boxes]]);
    // Every label at once, measured in the font it is drawn in, kept on its line and off the others.
    const place = () => {
      ctx.save();
      placed = placeLabels(drawn.filter(edge => edge.style.label).map(edge => {
        const { size, face } = labelFont(edge.style);
        ctx.font = `${size}px ${face}`;
        const lines = edge.style.label!.split('\n');
        return { id: edge.id, points: edge.points, width: Math.max(...lines.map(line => ctx.measureText(line).width)), height: lines.length * (size + LINE_GAP) };
      }), [...boxes.values()], frame);
      ctx.restore();
    };
    if (key !== geometryKey && sidesFor && !dragging) {
      geometryKey = key;
      const routes = routeEdges(boxes, edges, { direction, sidesFor, room });
      drawn = edges.flatMap(edge => {
        const points = routes.get(edge.id);
        return points ? [{ ...edge, points }] : [];
      });
      place();
    } else if (key !== geometryKey) {
      geometryKey = key;
      placed = new Map();
      drawn = edges.flatMap(edge => {
        const from = boxes.get(edge.source), to = boxes.get(edge.target);
        if (!from || !to) return [];
        const obstacles = [...boxes].filter(([id]) => id !== edge.source && id !== edge.target).map(([, box]) => box);
        return [{ ...edge, points: orthogonalRoute(from, to, { ...lanes.get(edge.id), loop: edge.source === edge.target, obstacles, direction }) }];
      });
      // Placing is a search over every label: skip it mid-drag and on very large drawings.
      if (!dragging && drawn.length <= PLACE_LIMIT) place();
    }
    const labelBackground = getComputedStyle(container).getPropertyValue('--background-hex').trim() || '#ffffff';
    const selectedIds = new Set(selected);
    const related = (edge: DrawnEdge) => focus != null && (edge.source === focus || edge.target === focus);
    const faded = (edge: DrawnEdge) => focus != null && !related(edge) && !selectedIds.has(edge.id);
    const active = (edge: DrawnEdge) => selectedIds.has(edge.id) || hovered === edge.id || related(edge);
    const ordered = [...drawn.filter(edge => !active(edge)), ...drawn.filter(active)];
    // The dashes of the selected node's connectors run toward the arrow, as React Flow's animated edges do.
    const dashOffset = -((performance.now() / 50) % 10);
    ctx.save();
    ctx.lineJoin = 'miter'; ctx.lineCap = 'butt'; ctx.shadowBlur = 0; ctx.shadowOffsetX = 0; ctx.shadowOffsetY = 0;
    for (const edge of ordered) {
      const style = edge.style, highlighted = active(edge);
      const colors = typeof style.color === 'object' ? style.color : { color: style.color || '#94a3b8' };
      const color = (highlighted ? colors.highlight : colors.color) || '#94a3b8';
      ctx.globalAlpha = faded(edge) ? 0.28 : highlighted ? 1 : colors.opacity ?? 1;
      ctx.strokeStyle = color; ctx.fillStyle = color;
      ctx.lineWidth = highlighted ? Math.max(2, Number(style.width || 1) + 1) : Number(style.width || 1);
      if (related(edge)) { ctx.setLineDash([5, 5]); ctx.lineDashOffset = dashOffset; }
      else ctx.setLineDash(Array.isArray(style.dashes) ? style.dashes : style.dashes ? [5, 5] : []);
      ctx.beginPath();
      edge.points.forEach((point, index) => { if (index) ctx.lineTo(point.x, point.y); else ctx.moveTo(point.x, point.y); });
      ctx.stroke(); ctx.setLineDash([]); ctx.lineDashOffset = 0;
      const arrow = typeof style.arrows === 'object' ? style.arrows.to : undefined;
      if (arrow === true || (typeof arrow === 'object' && arrow.enabled)) {
        const end = edge.points[edge.points.length - 1], previous = edge.points[edge.points.length - 2];
        const angle = Math.atan2(end.y - previous.y, end.x - previous.x);
        const size = Math.max(5, 12 * (typeof arrow === 'object' ? arrow.scaleFactor ?? 0.8 : 0.8));
        ctx.beginPath(); ctx.moveTo(end.x, end.y);
        ctx.lineTo(end.x - size * Math.cos(angle) + size * 0.4 * Math.sin(angle), end.y - size * Math.sin(angle) - size * 0.4 * Math.cos(angle));
        ctx.lineTo(end.x - size * Math.cos(angle) - size * 0.4 * Math.sin(angle), end.y - size * Math.sin(angle) + size * 0.4 * Math.cos(angle));
        ctx.closePath(); ctx.fill();
      }
    }
    // Draw labels last, at full opacity, to keep their text readable over crossing links.
    for (const edge of ordered) {
      edge.labelBox = undefined;
      if (!edge.style.label || faded(edge)) continue;
      const { font, size, face } = labelFont(edge.style);
      ctx.globalAlpha = 1; ctx.font = `${size}px ${face}`;
      ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
      const lines = edge.style.label.split('\n');
      const width = Math.max(...lines.map(line => ctx.measureText(line).width));
      const height = lines.length * (size + LINE_GAP);
      // Where the placement put it; otherwise beside the longest run of its route.
      const spot = placed.get(edge.id), label = spot ? null : routeLabel(edge.points);
      const x = spot ? spot.x - width / 2 : label!.horizontal ? label!.x - width / 2 : label!.x + 6;
      const y = spot ? spot.y : label!.horizontal ? label!.y - height / 2 - 4 : label!.y;
      const box = { left: x - 3, right: x + width + 3, top: y - height / 2 - 2, bottom: y + height / 2 + 2 };
      edge.labelBox = box;
      ctx.fillStyle = font.background || labelBackground;
      ctx.fillRect(box.left, box.top, box.right - box.left, box.bottom - box.top);
      ctx.fillStyle = font.color || '#64748b';
      lines.forEach((line, i) => ctx.fillText(line, x, y + (i - (lines.length - 1) / 2) * (size + LINE_GAP)));
    }
    ctx.restore();
  }

  function pointerMove(event: PointerEvent) {
    const rect = container.getBoundingClientRect();
    const point = { x: event.clientX - rect.left, y: event.clientY - rect.top };
    const next = event.buttons || network.getNodeAt(point) ? null : hitTest(network.DOMtoCanvas(point));
    if (next === hovered) return;
    hovered = next;
    if (canvas) canvas.style.cursor = next ? 'pointer' : originalCursor;
    network.redraw();
  }
  function pointerLeave() {
    if (!hovered) return;
    hovered = null;
    if (canvas) canvas.style.cursor = originalCursor;
    network.redraw();
  }
  // Nothing moves at rest: the canvas only redraws on its own while a node is selected.
  let frameId = 0, lastFrame = 0;
  function tick(time: number) {
    frameId = requestAnimationFrame(tick);
    if (time - lastFrame < 33) return;
    lastFrame = time;
    network.redraw();
  }
  function animate(on: boolean) {
    if (on && !frameId) frameId = requestAnimationFrame(tick);
    if (!on && frameId) { cancelAnimationFrame(frameId); frameId = 0; network.redraw(); }
  }
  function dragStart(params: { nodes?: unknown[] }) { if (params?.nodes?.length) dragging = true; }
  function dragEnd() { if (!dragging) return; dragging = false; network.redraw(); }
  network.on('beforeDrawing', draw);
  network.on('dragStart', dragStart);
  network.on('dragEnd', dragEnd);
  container.addEventListener('pointermove', pointerMove);
  container.addEventListener('pointerleave', pointerLeave);
  network.redraw();
  return { hitTest, animate, destroy() {
    if (frameId) cancelAnimationFrame(frameId);
    frameId = 0;
    network.off('beforeDrawing', draw);
    network.off('dragStart', dragStart);
    network.off('dragEnd', dragEnd);
    container.removeEventListener('pointermove', pointerMove);
    container.removeEventListener('pointerleave', pointerLeave);
    if (canvas) canvas.style.cursor = originalCursor;
    drawn = [];
  } };
}
