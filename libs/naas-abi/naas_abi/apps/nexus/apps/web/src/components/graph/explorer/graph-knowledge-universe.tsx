'use client';

/**
 * Overview › Knowledge universe (#2024): the graph in 3D, in two views.
 *   Classes      one super-node per class (its individuals set its size, its BFO bucket its
 *                colour) and the relations between classes summed by the read model.
 *   Individuals  the first pages of the graph's individuals and their neighbours (a few hundred,
 *                read when the view is picked), sized by their relations drawn.
 * Positions come from a force layout over the links: closeness says two are linked, not that
 * they mean the same. Drawn with three.js; a 2D view of the same layout without WebGL.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { CSS2DObject, CSS2DRenderer } from 'three/examples/jsm/renderers/CSS2DRenderer.js';
import { Maximize2, RotateCcw } from 'lucide-react';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import { readGraph } from '@/hooks/use-graph-request';
import { explorerRequest, type ExplorerOverview, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import {
  EXPLORE_BUDGET,
  forceLayout3d,
  individualsUniverse,
  universeFrame,
  universeModel,
  type Point3,
  type ReadIndividual,
  type ReadRelation,
  type UniverseNode,
} from '@/lib/graph-exploration';

/** The super-nodes drawn at most (the heaviest classes). */
export const UNIVERSE_BUDGET = 300;
/** The individuals view reads this many network pages of 100 (their neighbours come along). */
const INDIVIDUAL_PAGES = 3;
export type UniverseView = 'classes' | 'individuals';
type NetworkPage = { items: ReadIndividual[]; neighbors?: ReadIndividual[]; relations?: ReadRelation[]; has_more?: boolean; relations_truncated?: boolean };
type IndividualsRead = { pages: NetworkPage[]; loading: boolean; error: string | null; more: boolean };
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
  target,
  graphUri,
  overview,
  labels,
  bucketOf,
  onOpenClass,
  onOpenIndividual,
}: {
  target: KnowledgeGraphTarget;
  graphUri: string;
  overview: ExplorerOverview;
  labels: Map<string, string>;
  bucketOf: (classUri: string) => BfoBucketDef;
  onOpenClass: (classUri: string) => void;
  /** Explore an individual in Graphs. */
  onOpenIndividual: (uri: string) => void;
}) {
  const [view, setView] = useState<UniverseView>('classes');
  const [individuals, setIndividuals] = useState<IndividualsRead | null>(null);
  const wantIndividuals = view === 'individuals' || individuals !== null;
  // The individuals are read once, when their view is first picked; each page shows as it comes.
  useEffect(() => {
    if (!wantIndividuals) return;
    const controller = new AbortController();
    setIndividuals({ pages: [], loading: true, error: null, more: false });
    void (async () => {
      const pages: NetworkPage[] = [];
      const seen = new Set<string>();
      let more = true;
      // Pages until the spheres' budget is met: a page brings its seeds and their neighbours.
      while (more && pages.length < INDIVIDUAL_PAGES && seen.size < EXPLORE_BUDGET.subgraph) {
        const read = explorerRequest(target, 'network', { graph_uris: [graphUri], class_uris: [], search: '', offset: pages.length * 100, limit: 100 });
        const page = await readGraph<NetworkPage>(read.endpoint, JSON.stringify(read.body), controller.signal);
        pages.push(page);
        for (const item of [...page.items, ...(page.neighbors ?? [])]) seen.add(item.uri);
        more = !!page.has_more && page.items.length > 0;
        const going = more && pages.length < INDIVIDUAL_PAGES && seen.size < EXPLORE_BUDGET.subgraph;
        if (!controller.signal.aborted) setIndividuals({ pages: [...pages], loading: going, error: null, more });
      }
    })().catch((reason: unknown) => {
      if (!controller.signal.aborted)
        setIndividuals((current) => ({ pages: current?.pages ?? [], loading: false, error: reason instanceof Error ? reason.message : 'Could not read the individuals.', more: false }));
    });
    return () => controller.abort();
  }, [wantIndividuals, target, graphUri]);
  const model = useMemo(
    () =>
      view === 'classes'
        ? universeModel(overview.classes, overview.class_links, bucketOf, labels, UNIVERSE_BUDGET)
        : individualsUniverse(individuals?.pages ?? [], bucketOf),
    [view, overview, bucketOf, labels, individuals],
  );
  // Individuals are many and small: they sit closer than classes.
  const positions = useMemo(() => forceLayout3d(model.nodes, model.links, model.nodes.length > 200 ? 90 : 140, view === 'classes' ? 60 : 26, view === 'classes' ? 0.05 : 4), [model, view]);
  const host = useRef<HTMLDivElement | null>(null);
  const frame = useRef<HTMLDivElement | null>(null);
  const reset = useRef<() => void>(() => undefined);
  const [webgl] = useState(() => (typeof window === 'undefined' ? true : webglAvailable()));
  const [hover, setHover] = useState<{ node: UniverseNode; x: number; y: number } | null>(null);
  const [selected, setSelected] = useState<UniverseNode | null>(null);
  const buckets = useMemo(() => [...new Map(model.nodes.map((node) => [node.bucket.type, node.bucket])).values()], [model.nodes]);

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
    // Frame the classes: the camera stands far enough for all of them to fit.
    const { centre, reach, across, up: rise } = universeFrame(model.nodes, positions);
    const target = new THREE.Vector3(centre.x, centre.y, centre.z);
    // Far enough for the classes to fill the width or the height, whichever binds first.
    const half = Math.tan((camera.fov / 2) * (Math.PI / 180));
    const distance = Math.max(rise / half, across / (half * camera.aspect), reach * 0.8) * 1.12;
    const home = target.clone().add(new THREE.Vector3(0, distance * 0.12, distance));
    camera.position.copy(home);
    camera.far = distance * 20;
    camera.updateProjectionMatrix();
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.target.copy(target);
    controls.update();
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    scene.add(new THREE.AmbientLight(0xffffff, 0.75));
    const light = new THREE.DirectionalLight(0xffffff, 0.9);
    light.position.set(1, 1.5, 1);
    scene.add(light);

    const sphere = new THREE.SphereGeometry(1, 24, 16);
    const meshes: THREE.Mesh[] = [];
    const byId = new Map<string, UniverseNode>();
    const ordered = [...model.nodes].sort((a, b) => b.count - a.count);
    for (const node of model.nodes) {
      const p: Point3 = positions[node.id];
      const material = new THREE.MeshStandardMaterial({ color: node.bucket.color, roughness: 0.55, metalness: 0.05, emissive: node.bucket.color, emissiveIntensity: 0.12 });
      const mesh = new THREE.Mesh(sphere, material);
      mesh.position.set(p.x, p.y, p.z);
      mesh.scale.setScalar(node.radius);
      mesh.userData.id = node.id;
      scene.add(mesh);
      meshes.push(mesh);
      byId.set(node.id, node);
      if (ordered.indexOf(node) < LABELLED) {
        const tag = document.createElement('span');
        tag.className = 'graph-universe-tag';
        tag.textContent = node.label;
        const label = new CSS2DObject(tag);
        label.position.set(0, 1.4, 0);
        mesh.add(label);
      }
    }
    const linkMaterial = new THREE.MeshBasicMaterial({ color: 0x94a3b8, transparent: true, opacity: 0.45 });
    const cylinder = new THREE.CylinderGeometry(1, 1, 1, 6, 1, true);
    const up = new THREE.Vector3(0, 1, 0);
    for (const link of model.links) {
      const a = positions[link.source];
      const b = positions[link.target];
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
      for (const mesh of meshes) {
        const material = mesh.material as THREE.MeshStandardMaterial;
        material.emissiveIntensity = node && mesh.userData.id === node.id ? 0.6 : node ? 0.04 : 0.12;
        material.opacity = 1;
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
    const loop = () => {
      raf = requestAnimationFrame(loop);
      controls.update();
      renderer.render(scene, camera);
      labelsRenderer.render(scene, camera);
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

  const choose = (next: UniverseView) => {
    setView(next);
    setSelected(null);
    setHover(null);
  };
  const noun = view === 'classes' ? ['class', 'classes'] : ['individual', 'individuals'];
  const truncatedRelations = view === 'individuals' && (individuals?.pages ?? []).some((page) => page.relations_truncated);
  let empty: string | null = null;
  if (!model.nodes.length)
    empty =
      view === 'classes'
        ? 'No counted class yet: the universe appears once the graph\'s counts are computed.'
        : individuals?.loading || !individuals
          ? 'Reading the individuals…'
          : individuals.error || 'This graph holds no individuals.';

  return (
    <article ref={frame} className="ontology-hierarchy-bfo-card graph-universe" aria-labelledby="graph-universe-title">
      <div className="ontology-bfo-buckets-head">
        <div className="graph-universe-title">
          <h2 id="graph-universe-title" className="ontology-viz-title">
            Knowledge universe
          </h2>          <div className="ontology-hierarchy-gap-quick" role="group" aria-label="Universe view">
            {(['classes', 'individuals'] as const).map((id) => (
              <button key={id} type="button" className="ontology-quick-filter" aria-pressed={view === id} onClick={() => choose(id)}>
                {id === 'classes' ? 'Classes' : 'Individuals'}
              </button>
            ))}
          </div>
        </div>
        <div className="graph-universe-tools">
          <span className="graph-workspace-count">
            {model.nodes.length.toLocaleString()} {model.nodes.length === 1 ? noun[0] : noun[1]} · {model.links.length.toLocaleString()} {model.links.length === 1 ? 'link' : 'links'}
            {view === 'classes' && model.leftOut ? ` · the ${model.nodes.length} largest of ${model.nodes.length + model.leftOut}` : ''}
            {view === 'individuals' && individuals?.loading ? ' · reading more…' : view === 'individuals' && individuals?.more ? ` · read from the first ${(individuals.pages.length * 100).toLocaleString()} of the graph` : ''}
          </span>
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
          <div ref={host} className="graph-universe-stage" role="img" aria-label={`Knowledge universe: ${noun[1]} in 3D`} />
        ) : (
          <UniverseFlat nodes={model.nodes} links={model.links} positions={positions} onSelect={setSelected} />
        )}
        {hover ? (
          <div className="graph-universe-tooltip" style={{ left: hover.x + 12, top: hover.y + 12 }}>
            <strong>{hover.node.label}</strong>
            <span>
              {view === 'classes'
                ? `${hover.node.count.toLocaleString()} individuals · ${bfoBucketName(hover.node.bucket)}`
                : `${hover.node.detail || 'No class'} · ${hover.node.count.toLocaleString()} ${hover.node.count === 1 ? 'relation' : 'relations'} drawn`}
            </span>
          </div>
        ) : null}
        {selected ? (
          <div className="graph-universe-selection">
            <strong>{selected.label}</strong>
            <span>
              {view === 'classes' ? `${selected.count.toLocaleString()} individuals` : selected.detail || 'No class'} · {bfoBucketName(selected.bucket)}
            </span>
            <button type="button" className="ontology-quick-filter" onClick={() => (view === 'classes' ? onOpenClass(selected.id) : onOpenIndividual(selected.id))}>
              Explore in Graphs
            </button>
          </div>
        ) : null}
      </div>
      <ul className="graph-workspace-legend graph-universe-legend" aria-label="Legend">
        {buckets.map((bucket) => (
          <li key={bucket.type}>
            <span style={{ background: bucket.color }} />
            {bucket.label}
          </li>
        ))}
        <li className="graph-workspace-legend-note">
          {view === 'classes'
            ? 'Size: individuals of the class. Thickness: relations between classes.'
            : 'Size: relations drawn. Links: relations between the individuals read (the first pages of the graph and their neighbours).'}{' '}
          Positions: a force layout over the links, not a measure of meaning.
          {view === 'classes' && overview.class_links == null ? ' The links appear with the next count refresh of this graph.' : ''}
          {truncatedRelations ? ' Some relations were left out (200 per page at most).' : ''}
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
