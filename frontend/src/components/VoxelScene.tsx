/**
 * The 3D world view (react-three-fiber): one mesh per section and atlas page, built in mesher workers from the
 * section data and the render descriptors. Overlays (turtles, boxes, ghost blocks) are children in world coordinates.
 */
import { OrbitControls } from "@react-three/drei";
import { Canvas, type ThreeEvent } from "@react-three/fiber";
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { api } from "@/api/client";
import type { AtlasIndex, PaletteEntry } from "@/api/types";
import { fetchDescriptors } from "@/hooks/queries";
import { meshAsync } from "@/lib/meshPool";
import type { MeshGroup } from "@/lib/mesher";
import { buildLooks, type ColorMode, sourceView, type TextureSpace } from "@/lib/looks";
import type { DecodedSection } from "@/stores/worldStore";

export interface Pick {
  x: number;
  y: number;
  z: number;
  /** The empty cell in front of the clicked face. */
  front: { x: number; y: number; z: number };
}

interface Built {
  version: number;
  key: string;
  geometries: { page: number; geometry: THREE.BufferGeometry }[];
}

function toGeometry(g: MeshGroup): THREE.BufferGeometry {
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(g.positions, 3));
  geo.setAttribute("normal", new THREE.BufferAttribute(g.normals, 3));
  geo.setAttribute("uv", new THREE.BufferAttribute(g.uvs, 2));
  geo.setAttribute("color", new THREE.BufferAttribute(g.colors, 3));
  geo.setIndex(new THREE.BufferAttribute(g.indices, 1));
  geo.computeBoundingSphere();
  return geo;
}

/** Atlas pages as textures (nearest filtering, no flip: the mesher's v grows downwards). */
function useAtlasTextures(atlas: AtlasIndex | null | undefined, enabled: boolean) {
  const [space, setSpace] = useState<{ space: TextureSpace; textures: THREE.Texture[] } | null>(null);
  useEffect(() => {
    if (!atlas || !enabled) {
      setSpace(null);
      return;
    }
    let cancelled = false;
    const loader = new THREE.TextureLoader();
    Promise.all(
      Array.from({ length: atlas.pages }, (_, i) =>
        loader.loadAsync(`/api/content/atlas/page_${i}.png`).then((t) => {
          t.magFilter = THREE.NearestFilter;
          t.minFilter = THREE.NearestFilter;
          t.flipY = false;
          t.colorSpace = THREE.SRGBColorSpace;
          t.needsUpdate = true;
          return t;
        }),
      ),
    )
      .then((textures) => {
        if (cancelled) return;
        const pageHeights = textures.map((t) => (t.image as { height?: number } | undefined)?.height ?? atlas.size);
        setSpace({ space: { atlas, pageHeights }, textures });
      })
      .catch(() => !cancelled && setSpace(null));
    return () => {
      cancelled = true;
    };
  }, [atlas, enabled]);
  return space;
}

function paletteNames(sections: DecodedSection[]): string[] {
  const names = new Set<string>();
  for (const s of sections) for (const [n] of s.palette) names.add(n);
  return [...names];
}

function useSectionMeshes(
  sections: DecodedSection[],
  mode: ColorMode,
  space: TextureSpace | null,
  categories: Record<string, string> | undefined,
) {
  const [built, setBuilt] = useState<Record<string, Built>>({});
  const [descriptors, setDescriptors] = useState<Awaited<ReturnType<typeof fetchDescriptors>>>({});
  const namesKey = paletteNames(sections).sort().join("|");
  useEffect(() => {
    if (mode !== "texture" || !namesKey) return;
    let cancelled = false;
    void fetchDescriptors(namesKey.split("|")).then((d) => !cancelled && setDescriptors(d));
    return () => {
      cancelled = true;
    };
  }, [namesKey, mode]);
  const styleKey = `${mode}:${space ? "tex" : "flat"}:${Object.keys(descriptors).length}:${categories ? Object.keys(categories).length : 0}`;
  const current = useRef(built);
  current.current = built;
  useEffect(() => {
    let cancelled = false;
    const live = new Set(sections.map((s) => `${s.dim}:${s.key.join(",")}`));
    for (const s of sections) {
      const id = `${s.dim}:${s.key.join(",")}`;
      const have = current.current[id];
      if (have && have.version === s.version && have.key === styleKey) continue;
      const origin: [number, number, number] = [s.key[0] * 16, s.key[1] * 16, s.key[2] * 16];
      let blocks: Uint16Array = s.blocks.slice();
      let looks = buildLooks(s.palette as PaletteEntry[], { mode, descriptors, space, categories });
      if (mode === "source") ({ blocks, looks } = sourceView(s.blocks, s.sources, s.palette));
      void meshAsync(id, s.version, { blocks, sources: s.sources.slice(), looks, origin }).then((r) => {
        if (cancelled) return;
        setBuilt((prev) => {
          prev[id]?.geometries.forEach((g) => g.geometry.dispose());
          return { ...prev, [id]: { version: r.version, key: styleKey, geometries: r.out.groups.map((g) => ({ page: g.page, geometry: toGeometry(g) })) } };
        });
      });
    }
    setBuilt((prev) => {
      const gone = Object.keys(prev).filter((id) => !live.has(id));
      if (!gone.length) return prev;
      const next = { ...prev };
      for (const id of gone) {
        next[id]?.geometries.forEach((g) => g.geometry.dispose());
        delete next[id];
      }
      return next;
    });
    return () => {
      cancelled = true;
    };
  }, [sections, styleKey, mode, descriptors, space, categories]);
  return built;
}

export function VoxelScene({
  sections,
  mode,
  categories,
  target,
  onPick,
  children,
}: {
  sections: DecodedSection[];
  mode: ColorMode;
  categories?: Record<string, string>;
  target: [number, number, number];
  onPick?: (p: Pick, e: ThreeEvent<MouseEvent>) => void;
  children?: React.ReactNode;
}) {
  const [atlas, setAtlas] = useState<AtlasIndex | null>(null);
  useEffect(() => {
    if (mode !== "texture") return;
    let cancelled = false;
    api
      .get<AtlasIndex>("content/atlas")
      .then((a) => !cancelled && setAtlas(a))
      .catch(() => !cancelled && setAtlas(null));
    return () => {
      cancelled = true;
    };
  }, [mode]);
  const tex = useAtlasTextures(atlas, mode === "texture");
  const built = useSectionMeshes(sections, mode, tex?.space ?? null, categories);
  const materials = useMemo(() => {
    const flat = new THREE.MeshBasicMaterial({ vertexColors: true });
    const pages = (tex?.textures ?? []).map(
      (t) => new THREE.MeshBasicMaterial({ map: t, vertexColors: true, alphaTest: 0.1, side: THREE.DoubleSide }),
    );
    return { flat, pages };
  }, [tex]);
  const click = (e: ThreeEvent<MouseEvent>) => {
    if (!onPick || !e.face) return;
    e.stopPropagation();
    const n = e.face.normal;
    const p = e.point;
    const inside = { x: Math.floor(p.x - n.x * 0.5), y: Math.floor(p.y - n.y * 0.5), z: Math.floor(p.z - n.z * 0.5) };
    const front = { x: inside.x + Math.round(n.x), y: inside.y + Math.round(n.y), z: inside.z + Math.round(n.z) };
    onPick({ ...inside, front }, e);
  };
  return (
    <Canvas camera={{ position: [target[0] + 24, target[1] + 24, target[2] + 24], fov: 55, near: 0.1, far: 4000 }} data-testid="voxel-scene">
      <color attach="background" args={["#14161c"]} />
      <OrbitControls makeDefault target={target} />
      <gridHelper args={[256, 16, "#333", "#222"]} position={[Math.floor(target[0] / 16) * 16, -64, Math.floor(target[2] / 16) * 16]} />
      <group onClick={click}>
        {Object.entries(built).flatMap(([id, b]) =>
          b.geometries.map((g) => (
            <mesh key={`${id}:${g.page}`} geometry={g.geometry} material={g.page < 0 ? materials.flat : (materials.pages[g.page] ?? materials.flat)} />
          )),
        )}
      </group>
      {children}
    </Canvas>
  );
}

/** Outline of the inclusive box between two corners. */
export function BoxOutline({ a, b, color = "#f5c542" }: { a: [number, number, number]; b: [number, number, number]; color?: string }) {
  const min = [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.min(a[2], b[2])] as const;
  const sx = Math.abs(a[0] - b[0]) + 1;
  const sy = Math.abs(a[1] - b[1]) + 1;
  const sz = Math.abs(a[2] - b[2]) + 1;
  const geo = useMemo(() => new THREE.EdgesGeometry(new THREE.BoxGeometry(sx, sy, sz)), [sx, sy, sz]);
  return (
    <lineSegments geometry={geo} position={[min[0] + sx / 2, min[1] + sy / 2, min[2] + sz / 2]}>
      <lineBasicMaterial color={color} />
    </lineSegments>
  );
}

/** Translucent unit cubes (ghost blocks, reservations, task hints), instanced. */
export function Cubes({ cells, color, opacity = 0.35, scale = 1 }: { cells: [number, number, number][]; color: string; opacity?: number; scale?: number }) {
  const ref = useRef<THREE.InstancedMesh>(null);
  useEffect(() => {
    const m = ref.current;
    if (!m) return;
    const o = new THREE.Object3D();
    cells.forEach(([x, y, z], i) => {
      o.position.set(x + 0.5, y + 0.5, z + 0.5);
      o.scale.setScalar(scale);
      o.updateMatrix();
      m.setMatrixAt(i, o.matrix);
    });
    m.count = cells.length;
    m.instanceMatrix.needsUpdate = true;
  }, [cells, scale]);
  if (!cells.length) return null;
  return (
    <instancedMesh ref={ref} args={[undefined, undefined, cells.length]} raycast={() => null}>
      <boxGeometry args={[1, 1, 1]} />
      <meshBasicMaterial color={color} transparent opacity={opacity} depthWrite={false} />
    </instancedMesh>
  );
}

const HEADING_YAW = [Math.PI, Math.PI / 2, 0, -Math.PI / 2];

const SELECTED_EDGES = new THREE.EdgesGeometry(new THREE.BoxGeometry(1.05, 1.05, 1.05));

/**
 * A text label drawn into a canvas texture on a sprite. It stays inside the WebGL scene: DOM overlays (drei `Html`)
 * are removed outside React's commit when the canvas unmounts, which threw `removeChild` errors on navigation.
 */
function Label({ text, y }: { text: string; y: number }) {
  const sprite = useMemo(() => {
    const px = 32;
    const canvas = document.createElement("canvas");
    const ctx = canvas.getContext("2d");
    const font = `${px}px ui-monospace, monospace`;
    let w = text.length * px * 0.62;
    if (ctx) {
      ctx.font = font;
      w = ctx.measureText(text).width;
    }
    canvas.width = Math.ceil(w + px * 0.5);
    canvas.height = Math.ceil(px * 1.4);
    if (ctx) {
      ctx.fillStyle = "rgba(0,0,0,0.7)";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.font = font;
      ctx.fillStyle = "#ffffff";
      ctx.textBaseline = "middle";
      ctx.fillText(text, px * 0.25, canvas.height / 2);
    }
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    const material = new THREE.SpriteMaterial({ map: texture, depthTest: false, transparent: true });
    const height = 0.45;
    return { material, texture, scale: [(height * canvas.width) / canvas.height, height, 1] as [number, number, number] };
  }, [text]);
  useEffect(
    () => () => {
      sprite.texture.dispose();
      sprite.material.dispose();
    },
    [sprite],
  );
  return <sprite material={sprite.material} scale={sprite.scale} position={[0, y, 0]} renderOrder={10} />;
}

export function TurtleMarker({
  x,
  y,
  z,
  heading,
  color,
  label,
  selected,
  onClick,
}: {
  x: number;
  y: number;
  z: number;
  heading: number;
  color: string;
  label: string;
  selected?: boolean;
  onClick?: () => void;
}) {
  return (
    <group position={[x + 0.5, y + 0.5, z + 0.5]} rotation={[0, HEADING_YAW[heading] ?? 0, 0]}>
      <mesh
        onClick={(e) => {
          e.stopPropagation();
          onClick?.();
        }}
      >
        <boxGeometry args={[0.8, 0.8, 0.8]} />
        <meshBasicMaterial color={color} />
      </mesh>
      <mesh position={[0, 0, -0.45]}>
        <boxGeometry args={[0.3, 0.3, 0.1]} />
        <meshBasicMaterial color="#111" />
      </mesh>
      {selected ? (
        <lineSegments geometry={SELECTED_EDGES}>
          <lineBasicMaterial color="#ffffff" />
        </lineSegments>
      ) : null}
      <Label text={label} y={0.95} />
    </group>
  );
}
