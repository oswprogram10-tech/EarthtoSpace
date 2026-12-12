import { priority } from "./visibility.js";
import { landscape, projection, footprint } from "./gis.js";
import { orientation } from "./transforms.js";
import { OBB } from "three/addons/math/OBB.js";
import { atlasPlugin, texture } from "./atlas.js";
import { paletteFor } from "./kit.js";
import * as T from "three";
import { GLTFExporter } from "three/addons/exporters/GLTFExporter.js";
import { pen, rad, V, theme, ground, space } from "./kit.js";
import { library, socket, check } from "./scenes.js";
const bytes = (g) =>
  Object.values(g.attributes).reduce(
    (a, b) => a + b.array.byteLength,
    g.index.array.byteLength,
  );
export function compile(s, instanced = true) {
  check(s.c);
  const root = new T.Group(),
    cache = new Map(),
    instances = new Map(),
    boxes = new Map(),
    oriented = new Map(),
    errors = [],
    byKey = new Map();
  const material = new T.MeshStandardMaterial({
    vertexColors: true,
    map: instanced ? texture() : null,
    roughness: 0.65,
    metalness: 0.16,
  });
  material.name = "ets.palette";
  root.name = "ets.visual." + s.name;
  let memory = 0,
    triangles = 0;
  if (!s.nodes.length || s.nodes.length > 50000) throw Error("1–50000 modules");
  for (let n of s.nodes) {
    if (
      typeof n.key !== "string" ||
      byKey.has(n.key) ||
      typeof n.id !== "string" ||
      n.pos.length !== 3 ||
      n.scale.length !== 3 ||
      ![
        ...n.pos,
        ...n.scale,
        n.yaw,
        n.pitch ?? 0,
        n.roll ?? 0,
        n.grade ?? 0,
        n.variant ?? 0,
      ].every((a) => Number.isFinite(a) && Math.abs(a) < 1e6) ||
      n.scale.some((v) => v <= 0)
    )
      throw Error("Invalid transform or duplicate key");
    byKey.set(n.key, n);
    let id = Object.hasOwn(library, n.id) ? n.id : "base";
    if (id !== n.id) errors.push("missing " + n.key + " " + n.id);
    const key = JSON.stringify([id, n.variant || 0, n.grade || 0]);
    if (!cache.has(key)) {
      const cfg = { ...s.c, seed: s.c.seed + (n.variant || 0) };
      const p = pen({ ...cfg, palette: paletteFor(cfg, id) });
      if (id === "scape") landscape(s, p);
      else library[id].build(p);
      let g = p.finish();
      if (n.grade) {
        g.applyMatrix4(new T.Matrix4().makeShear(n.grade, 0, 0, 0, 0, 0));
        g.computeBoundingBox();
      }
      memory += bytes(g);
      cache.set(key, g);
      instances.set(key, []);
    }
    let g = cache.get(key),
      mat = new T.Matrix4()
        .makeRotationFromQuaternion(orientation(n))
        .scale(V(...n.scale))
        .setPosition(...n.pos);
    const box = g.boundingBox.clone().applyMatrix4(mat);
    boxes.set(n.key, box);
    if (s.family !== "benchmark") {
      const obb = new OBB().fromBox3(g.boundingBox);
      obb.center.applyMatrix4(mat);
      obb.halfSize
        .multiply(V(...n.scale))
        .addScalar(-0.0005)
        .max(V());
      obb.rotation.setFromMatrix4(
        new T.Matrix4().makeRotationFromQuaternion(orientation(n)),
      );
      oriented.set(n.key, obb);
    }
    triangles += g.index.count / 3;
    if (instanced) instances.get(key).push([mat, n.key]);
    else {
      const mesh = new T.Mesh(g, material);
      mesh.name = n.key + " " + id;
      mesh.applyMatrix4(mat);
      root.add(mesh);
    }
  }
  if (instanced)
    for (let [key, items] of instances) {
      let mesh = new T.InstancedMesh(cache.get(key), material, items.length);
      if (s.family === "city") {
        items.forEach((row) => row.push(priority(byKey.get(row[1]))));
        items.sort((a, b) => a[2] - b[2]);
        mesh.userData.ranks = items.map((a) => a[2]);
      }
      items.forEach(([m], i) => mesh.setMatrixAt(i, m));
      mesh.userData.keys = items.map((v) => v[1]);
      mesh.name = key;
      mesh.computeBoundingSphere();
      root.add(mesh);
    }
  const bounds = new T.Box3();
  for (let b of boxes.values()) bounds.union(b);
  const slots = [
    ...new Set([...cache.values()].flatMap((g) => g.userData.slots)),
  ];
  const dispose = () => {
    for (let g of cache.values()) g.dispose();
    for (let m of root.children) m.dispose?.();
    material.map?.dispose();
    material.dispose();
  };
  if (s.family !== "benchmark") validate(s, boxes, errors, byKey, oriented);
  return {
    root,
    cache,
    boxes,
    slots,
    memory,
    triangles,
    bounds,
    errors,
    dispose,
    material,
  };
}
function validate(s, boxes, errors, map, oriented) {
  const used = new Set(),
    neighbors = new Map(),
    queue = [];
  for (let [[ka, sa], [kb, sb]] of s.links) {
    const a = map.get(ka),
      b = map.get(kb),
      u = a && socket(a, sa),
      v = b && socket(b, sb);
    if (!u || !v || ka === kb) {
      errors.push("broken " + ka + " " + kb);
      continue;
    }
    for (const [k, l, t] of [
      [ka, kb, sa],
      [kb, ka, sb],
    ]) {
      const key = JSON.stringify([k, t]);
      if (used.has(key)) errors.push("occupied " + k);
      used.add(key);
      if (!neighbors.has(k)) neighbors.set(k, []);
      neighbors.get(k).push(l);
    }
    if (!u.accepts.includes(v.type) || !v.accepts.includes(u.type))
      errors.push("type " + ka + " " + kb);
    if (u.dir.dot(v.dir) > -0.999) errors.push("direction " + ka + " " + kb);
    if (u.point.distanceTo(v.point) > 0.001)
      errors.push("gap " + ka + " " + kb);
  }
  const seen = new Set();
  queue.push(s.nodes[0].key);
  while (queue.length) {
    let k = queue.pop();
    if (!seen.has(k)) {
      seen.add(k);
      queue.push(...(neighbors.get(k) || []));
    }
  }
  const order = s.nodes
    .filter((n) => !["water", "land", "scape"].includes(n.id))
    .sort((a, b) => boxes.get(a.key).min.x - boxes.get(b.key).min.x);
  for (let [i, n] of order.entries()) {
    const b = boxes.get(n.key);
    if (space[n.id] && !seen.has(n.key)) errors.push("detached " + n.key);
    if (n.id === "dock") {
      const dir = V(1, 0, 0).applyQuaternion(orientation(n));
      const front = V(...n.pos).addScaledVector(dir, n.scale[0] + 0.01);
      for (let o of order)
        if (
          o !== n &&
          oriented
            .get(o.key)
            .intersectRay(new T.Ray(front, dir), V())
            ?.distanceTo(front) < 3
        )
          errors.push("blocked " + n.key + " " + o.key);
    }
    for (let j = i + 1; j < order.length; j++) {
      let o = order[j],
        c = boxes.get(o.key);
      if (c.min.x >= b.max.x - 0.001) break;
      if (
        b.intersectsBox(c) &&
        oriented.get(n.key).intersectsOBB(oriented.get(o.key))
      )
        errors.push("overlap " + n.key + " " + o.key);
    }
  }
  if (s.gis) {
    for (const { i, j, x, y, z } of s.junctions)
      for (const idx of [i, j]) {
        if (
          !s.network[idx]?.chain.some(
            (a) => Math.hypot(a.x - x, a.y - y, a.z - z) < 0.001,
          )
        )
          errors.push("junction " + idx);
      }
    const geo = projection(s.gis);
    const base = map.get("site");
    if (
      !base ||
      base.id !== "scape" ||
      base.pos.some(Boolean) ||
      base.yaw ||
      base.scale.some((n) => n !== 1)
    )
      errors.push("surface site");
    for (const n of order) {
      if (n.zone === "harbor") continue;
      const [x, y, z] = n.pos,
        b = boxes.get(n.key),
        r = Math.max(4.8, b.max.x - x, b.max.z - z, x - b.min.x, z - b.min.z);
      const f = footprint(geo, x, z, r);
      if (
        f.wet ||
        f.slope > s.c.slopeLimit ||
        Math.abs(x) + r > geo.w / 2 ||
        Math.abs(z) + r > geo.l / 2 ||
        Math.abs(f.max + 0.035 - y) > 0.05
      )
        errors.push("terrain " + n.key);
    }
  } else if (s.family === "city") {
    const cells = new Map(s.cells.map((c) => [c.key, c]));
    for (let n of order) {
      const b = boxes.get(n.key);
      if (!["rail", "road", "harbor"].includes(n.zone)) {
        for (
          let x = Math.floor((b.min.x + 6 + 0.001) / 12);
          x <= Math.floor((b.max.x + 6 - 0.001) / 12);
          x++
        )
          for (
            let z = Math.floor((b.min.z + 6 + 0.001) / 12);
            z <= Math.floor((b.max.z + 6 - 0.001) / 12);
            z++
          ) {
            let t = cells.get(x + "," + z);
            if (
              !t ||
              t.water ||
              t.slope > s.c.slopeLimit ||
              Math.abs(t.h - b.min.y) > 0.01
            )
              errors.push("terrain " + n.key);
          }
      }
    }
    for (let r of s.routes) {
      let n = map.get(r.key);
      if (
        !n ||
        Math.abs(n.pos[0] - 12 * r.x) +
          Math.abs(n.pos[2] - 12 * r.z) +
          Math.abs(n.pos[1] - (r.hi + r.lo) / 2) +
          Math.abs(n.grade - (r.hi - r.lo) / 12) >
          0.001 ||
        n.yaw !== (r.vertical ? -90 : 0) ||
        n.scale.some((a) => a !== 1)
      )
        errors.push("surface " + r.key);
    }
  }
}
export async function encode(model, binary = true) {
  const out = await new GLTFExporter()
    .register(atlasPlugin)
    .parseAsync(model.root, {
      binary,
      onlyVisible: true,
      trs: true,
    });
  return binary
    ? new Uint8Array(out)
    : new TextEncoder().encode(JSON.stringify(out));
}
export async function manifest(s, m, data) {
  const ids = [...new Set(s.nodes.map((n) => n.id))],
    groups = ids.map((id) => library[id]?.group);
  const sha = Array.from(
    new Uint8Array(await crypto.subtle.digest("SHA-256", data)),
    (b) => b.toString(16).padStart(2, "0"),
  ).join("");
  return {
    schema: s.format,
    asset_id: "ets.visual." + s.family + "." + s.name,
    model_family: s.family,
    module_id: ids.map((i) => "ets.visual.module." + i),
    variant_id: sha.slice(0, 16),
    semantic_tags: [...new Set(groups)],
    era_candidate: s.c.era,
    visual_style: s.c.palette || (s.c.era >= 5 ? "Role mix" : theme(s.c.era)),
    dimensions: m.bounds.getSize(V()).toArray(),
    coordinate_system: s.gis
      ? "RH +Y up, local scaled DEM, +X east, +Z south"
      : "RH +Y up, metres (illustrative)",
    pivot: [0, 0, 0],
    bounding_box: [m.bounds.min.toArray(), m.bounds.max.toArray()],
    sockets: s.nodes.flatMap((n) =>
      (space[n.id]?.sockets || []).map((a) => {
        let u = socket(n, a.id);
        return {
          ...a,
          node: n.key,
          position: u.point.toArray(),
          direction: u.dir.toArray(),
          up: u.up.toArray(),
        };
      }),
    ),
    material_slots: m.slots,
    texture_references: ["embedded:ets.detail"],
    palette_by_node: Object.fromEntries(
      s.nodes.map((n) => [
        n.key,
        paletteFor({ ...s.c, seed: s.c.seed + (n.variant || 0) }, n.id),
      ]),
    ),
    LOD: s.c.lod,
    source: "asset_lab procedural / " + s.name,
    license: s.gis
      ? "Original procedural artwork with separate DEM rights. See terrain_source and DEM-ATTRIBUTION.md"
      : "Original project artwork / rights reserved",
    sha256: sha,
    compatible_building_ids: [
      ...new Set(ids.map((i) => library[i]?.building).filter(Boolean)),
    ],
    observed_or_interpretive: s.gis
      ? "Input elevation grid / interpretive water, transport and buildings"
      : "GENERATED / interpretive",
    generation_seed: s.c.seed,
    settings: s.c,
    terrain_source: s.gis
      ? {
          crs: s.gis.crs,
          nw: s.gis.nw,
          se: s.gis.se,
          sources: s.gis.sources,
          units: "scaled DEM / interpretive buildings",
        }
      : undefined,
    triangles: m.triangles,
    instances: s.nodes.length,
    mesh_bytes: m.memory,
    file_bytes: data.length,
    errors: m.errors,
  };
}
