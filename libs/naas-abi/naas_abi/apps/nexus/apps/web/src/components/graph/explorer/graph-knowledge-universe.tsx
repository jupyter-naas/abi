'use client';

/**
 * Overview › Knowledge universe (#2024): the graph's classes in 3D, one super-node per class
 * (its individuals set its size, its BFO bucket its colour) and the relations between classes
 * summed by the read model.
 * Positions come from a force layout over the links: closeness says two are linked, not that
 * they mean the same. Drawn with three.js; a 2D view of the same layout without WebGL.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { CSS2DObject, CSS2DRenderer } from 'three/examples/jsm/renderers/CSS2DRenderer.js';
import { Maximize2, RotateCcw } from 'lucide-react';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import type { ExplorerOverview } from '@/lib/graph-explorer';
import { declutterLabels, forceLayout3d, universeFrame, universeModel, type LabelBox, type Point3, type UniverseNode } from '@/lib/graph-exploration';

/** The super-nodes drawn at most (the heaviest classes). */
export const UNIVERSE_BUDGET = 300;
/** The heaviest classes' names are bold; every other class is named too, smaller, where its
 *  name overlaps no heavier one (zooming in shows more of them). */
const LABELLED = 14;

function webglAvailable(): boolean {
  try {
    const canvas = document.createElement('canvas');
    return !!(canvas.getContext('webgl2') || canvas.getContext('webgl'));
  } catch {
    return false;
  }
}

export default function GraphKnowledgeUniverse({
  overview,
  labels,
  bucketOf,
  onOpenClass,
  titled = true,
}: {
  overview: ExplorerOverview;
  labels: Map<string, string>;
  bucketOf: (classUri: string) => BfoBucketDef;
  onOpenClass: (classUri: string) => void;
  /** Its "Knowledge universe" title; the Knowledge tab shows none. */
  titled?: boolean;
}) {
  const model = useMemo(() => universeModel(overview.classes, overview.class_links, bucketOf, labels, UNIVERSE_BUDGET), [overview, bucketOf, labels]);
  const positions = useMemo(() => forceLayout3d(model.nodes, model.links), [model]);
  const host = useRef<HTMLDivElement | null>(null);
  const frame = useRef<HTMLDivElement | null>(null);
  const reset = useRef<() => void>(() => undefined);
  const [webgl] = useState(() => (typeof window === 'undefined' ? true : webglAvailable()));
  const [hover, setHover] = useState<{ node: UniverseNode; x: number; y: number } | null>(null);
  const [selected, setSelected] = useState<UniverseNode | null>(null);

  useEffect(() => {
    const element = host.current;
    if (!element || !webgl || !model.nodes.length) return;
    const width = element.clientWidth || 800;
    const height = element.clientHeight || 420;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(width, height);
    element.appendChild(renderer.domElement);
    const labelsRenderer = new CSS2DRenderer();
    labelsRenderer.setSize(width, height);
    labelsRenderer.domElement.className = 'graph-universe-labels';
    element.appendChild(labelsRenderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(50, width / height, 1, 20000);
    // A round drawing in a wide stage leaves its sides empty: spread it sideways to the
    // stage's shape (twice at most), so the classes and their links take the room.
    const before = universeFrame(model.nodes, positions);
    const stretch = Math.min(2, Math.max(1, ((width / height) * before.up) / before.across));
    const placed: Record<string, Point3> = Object.fromEntries(
      Object.entries(positions).map(([id, p]) => [id, { ...p, x: before.centre.x + (p.x - before.centre.x) * stretch }]),
    );
    // Frame the classes: the camera stands far enough for all of them to fit.
    const { centre, reach, across, up: rise, depth } = universeFrame(model.nodes, placed);
    const target = new THREE.Vector3(centre.x, centre.y, centre.z);
    // Far enough for the classes to fill the width or the height, whichever binds first.
    const half = Math.tan((camera.fov / 2) * (Math.PI / 180));
    // Straight in front of the middle, so the drawing sits at the centre of the stage.
    const distance = (Math.max(rise / half, across / (half * camera.aspect), reach * 0.8) + depth) * 1.08;
    const home = target.clone().add(new THREE.Vector3(0, 0, distance));
    camera.position.copy(home);
    camera.far = distance * 20;
    camera.updateProjectionMatrix();
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.target.copy(target);
    controls.update();
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;

    const sphere = new THREE.SphereGeometry(1, 24, 16);
    const meshes: THREE.Mesh[] = [];
    const byId = new Map<string, UniverseNode>();
    const ordered = [...model.nodes].sort((a, b) => b.count - a.count);
    const rank = new Map(ordered.map((node, index) => [node.id, index]));
    const tags: Array<{ tag: HTMLSpanElement; label: CSS2DObject; rank: number; width: number }> = [];
    for (const node of model.nodes) {
      const p: Point3 = placed[node.id];
      // Flat colour: no light, no shade, each sphere its bucket's colour as the legend shows it.
      const material = new THREE.MeshBasicMaterial({ color: node.bucket.color, transparent: true, opacity: 1 });
      const mesh = new THREE.Mesh(sphere, material);
      mesh.position.set(p.x, p.y, p.z);
      mesh.scale.setScalar(node.radius);
      mesh.userData.id = node.id;
      scene.add(mesh);
      meshes.push(mesh);
      byId.set(node.id, node);
      const tag = document.createElement('span');
      const order = rank.get(node.id) ?? 0;
      tag.className = order < LABELLED ? 'graph-universe-tag' : 'graph-universe-tag is-minor';
      tag.textContent = node.label;
      const label = new CSS2DObject(tag);
      label.position.set(0, 1.4, 0);
      mesh.add(label);
      tags.push({ tag, label, rank: order, width: 0 });
    }
    tags.sort((a, b) => a.rank - b.rank);
    // Each label's place on screen, heaviest first: one that would overlap a heavier one hides.
    const spot = new THREE.Vector3();
    const declutter = () => {
      const w = element.clientWidth || width;
      const h = element.clientHeight || height;
      const boxes = tags.map((item): LabelBox | null => {
        item.label.getWorldPosition(spot).project(camera);
        if (spot.z > 1) return null;
        if (!item.width) item.width = item.tag.offsetWidth;
        return { x: ((spot.x + 1) / 2) * w, y: ((1 - spot.y) / 2) * h, width: item.width || item.tag.textContent!.length * 6, height: item.tag.offsetHeight || 13 };
      });
      declutterLabels(boxes).forEach((shown, index) => {
        tags[index].tag.style.visibility = shown ? 'visible' : 'hidden';
      });
    };
    const linkMaterial = new THREE.MeshBasicMaterial({ color: 0x64748b, transparent: true, opacity: 0.7 });
    const cylinder = new THREE.CylinderGeometry(1, 1, 1, 6, 1, true);
    const up = new THREE.Vector3(0, 1, 0);
    for (const link of model.links) {
      const a = placed[link.source];
      const b = placed[link.target];
      const from = new THREE.Vector3(a.x, a.y, a.z);
      const to = new THREE.Vector3(b.x, b.y, b.z);
      const direction = to.clone().sub(from);
      const mesh = new THREE.Mesh(cylinder, linkMaterial);
      mesh.position.copy(from.clone().add(to).multiplyScalar(0.5));
      mesh.scale.set(link.width, direction.length(), link.width);
      mesh.quaternion.setFromUnitVectors(up, direction.normalize());
      scene.add(mesh);
    }

    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    const pick = (event: PointerEvent): UniverseNode | null => {
      const box = renderer.domElement.getBoundingClientRect();
      pointer.x = ((event.clientX - box.left) / box.width) * 2 - 1;
      pointer.y = -((event.clientY - box.top) / box.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const hit = raycaster.intersectObjects(meshes, false)[0];
      return hit ? byId.get(String(hit.object.userData.id)) ?? null : null;
    };
    const onMove = (event: PointerEvent) => {
      const node = pick(event);
      const box = element.getBoundingClientRect();
      setHover(node ? { node, x: event.clientX - box.left, y: event.clientY - box.top } : null);
      renderer.domElement.style.cursor = node ? 'pointer' : 'grab';
    };
    let down = { x: 0, y: 0 };
    const onDown = (event: PointerEvent) => {
      down = { x: event.clientX, y: event.clientY };
    };
    const onUp = (event: PointerEvent) => {
      // A drag turns the camera; only a click selects.
      if (Math.hypot(event.clientX - down.x, event.clientY - down.y) > 4) return;
      const node = pick(event);
      setSelected(node);
      // A selection fades the other classes.
      for (const mesh of meshes) {
        const material = mesh.material as THREE.MeshBasicMaterial;
        material.opacity = !node || mesh.userData.id === node.id ? 1 : 0.3;
      }
    };
    renderer.domElement.addEventListener('pointermove', onMove);
    renderer.domElement.addEventListener('pointerdown', onDown);
    renderer.domElement.addEventListener('pointerup', onUp);
    const resize = new ResizeObserver(() => {
      const w = element.clientWidth || width;
      const h = element.clientHeight || height;
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h);
      labelsRenderer.setSize(w, h);
    });
    resize.observe(element);
    reset.current = () => {
      camera.position.copy(home);
      controls.target.copy(target);
      controls.update();
    };
    let raf = 0;
    let frame = 0;
    const loop = () => {
      raf = requestAnimationFrame(loop);
      controls.update();
      renderer.render(scene, camera);
      labelsRenderer.render(scene, camera);
      // A few times a second: enough to follow the camera, light on the page.
      if (frame++ % 8 === 0) declutter();
    };
    loop();
    return () => {
      cancelAnimationFrame(raf);
      resize.disconnect();
      controls.dispose();
      renderer.domElement.removeEventListener('pointermove', onMove);
      renderer.domElement.removeEventListener('pointerdown', onDown);
      renderer.domElement.removeEventListener('pointerup', onUp);
      for (const mesh of meshes) (mesh.material as THREE.Material).dispose();
      sphere.dispose();
      cylinder.dispose();
      linkMaterial.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
      element.removeChild(renderer.domElement);
      element.removeChild(labelsRenderer.domElement);
    };
  }, [model, positions, webgl]);

  const fullscreen = () => {
    const node = frame.current;
    if (!node) return;
    if (document.fullscreenElement) void document.exitFullscreen();
    else void node.requestFullscreen?.();
  };

  const empty = model.nodes.length ? null : "No counted class yet: the universe appears once the graph's counts are computed.";

  return (
    <article ref={frame} className="ontology-hierarchy-bfo-card graph-universe" aria-label="Knowledge universe">
      <div className="ontology-bfo-buckets-head">
        <div className="graph-universe-heading">
          {titled ? (
            <h2 className="ontology-viz-title">
              Knowledge universe
            </h2>
          ) : null}
          <span className="graph-workspace-count graph-universe-meta">
            {model.nodes.length.toLocaleString()} {model.nodes.length === 1 ? 'class' : 'classes'} · {model.links.length.toLocaleString()} {model.links.length === 1 ? 'link' : 'links'}
            {model.leftOut ? ` · the ${model.nodes.length} largest of ${model.nodes.length + model.leftOut}` : ''}
          </span>
        </div>
        <div className="graph-universe-tools">
          <button type="button" className="graph-icon-button" title="Reset the camera" aria-label="Reset the camera" onClick={() => reset.current()}>
            <RotateCcw size={14} aria-hidden />
          </button>
          <button type="button" className="graph-icon-button" title="Full screen" aria-label="Full screen" onClick={fullscreen}>
            <Maximize2 size={14} aria-hidden />
          </button>
        </div>
      </div>
      <div className="graph-universe-viewport">
        {empty ? (
          <p className="ontology-dashboard-empty graph-universe-stage graph-universe-empty">{empty}</p>
        ) : webgl ? (
          <div ref={host} className="graph-universe-stage" role="img" aria-label="Knowledge universe: classes in 3D" />
        ) : (
          <UniverseFlat nodes={model.nodes} links={model.links} positions={positions} onSelect={setSelected} />
        )}
        {hover ? (
          <div className="graph-universe-tooltip" style={{ left: hover.x + 12, top: hover.y + 12 }}>
            <strong>{hover.node.label}</strong>
            <span>{`${hover.node.count.toLocaleString()} individuals · ${bfoBucketName(hover.node.bucket)}`}</span>
          </div>
        ) : null}
        {selected ? (
          <div className="graph-universe-selection">
            <strong>{selected.label}</strong>
            <span>
              {selected.count.toLocaleString()} individuals · {bfoBucketName(selected.bucket)}
            </span>
            <button type="button" className="ontology-quick-filter" onClick={() => onOpenClass(selected.id)}>
              Explore in Graphs
            </button>
          </div>
        ) : null}
      </div>
      <ul className="graph-workspace-legend graph-universe-legend" aria-label="How to read it">
        <li className="graph-workspace-legend-note">
          Size: individuals of the class. Thickness: relations between classes. Positions: a force layout over the links, not a measure of
          meaning.
          {overview.class_links == null ? ' The links appear with the next count refresh of this graph.' : ''}
        </li>
      </ul>
    </article>
  );
}

/** The same layout seen from the front, for browsers without WebGL. */
function UniverseFlat({
  nodes,
  links,
  positions,
  onSelect,
}: {
  nodes: UniverseNode[];
  links: Array<{ source: string; target: string; width: number }>;
  positions: Record<string, Point3>;
  onSelect: (node: UniverseNode) => void;
}) {
  const xs = nodes.map((node) => positions[node.id].x);
  const ys = nodes.map((node) => positions[node.id].y);
  const pad = 30;
  const minX = Math.min(...xs) - pad;
  const minY = Math.min(...ys) - pad;
  const w = Math.max(...xs) - minX + pad;
  const h = Math.max(...ys) - minY + pad;
  return (
    <svg className="graph-universe-stage" viewBox={`${minX} ${minY} ${w} ${h}`} role="img" aria-label="Knowledge universe: classes in 2D">
      {links.map((link) => (
        <line
          key={`${link.source}|${link.target}`}
          x1={positions[link.source].x}
          y1={positions[link.source].y}
          x2={positions[link.target].x}
          y2={positions[link.target].y}
          stroke="#94a3b8"
          strokeOpacity={0.5}
          strokeWidth={link.width * 2}
        />
      ))}
      {nodes.map((node) => (
        <circle key={node.id} cx={positions[node.id].x} cy={positions[node.id].y} r={node.radius} fill={node.bucket.color} onClick={() => onSelect(node)}>
          <title>{`${node.label}: ${node.count.toLocaleString()} individuals`}</title>
        </circle>
      ))}
    </svg>
  );
}