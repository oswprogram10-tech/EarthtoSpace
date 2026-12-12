import * as T from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
export const rad = Math.PI / 2,
  V = (...a) => new T.Vector3(...a);
export const palettes = {
  Copperplate: "d6c4aa 965b48 614c40 3d484c b28c5e 939e79 587782 989384 e2d1af",
  Meridian: "d6caba 936452 495961 243d51 c98744 829479 417686 8f9690 eadcb6",
  Downlink: "e3e7e6 607987 425664 173456 ef8545 78a490 407b98 92a5ad 8ddfef",
  Vector: "e5f3fa 688ca6 364860 142b53 26d6bf 679090 256087 91abba f0b354",
  Ceramic: "dadad6 8c7461 465660 2e4454 b8734b 88927a 567e8c 94a7ab d7c9a6",
  Polar: "dce4ed 7385a1 435060 283b5b e6aa4f 81a391 427796 94a1b3 aad2ee",
  Foundry: "c4c7c4 975842 41464f 2a3d57 e19c50 798e79 476786 858992 b8d3e1",
  Regolith: "d7b09a 8e442c 5f4441 25314a ff9342 987059 496990 a17a63 f6dc94",
};
export const theme = (e) =>
  [
    "",
    "Copperplate",
    "Copperplate",
    "Meridian",
    "Downlink",
    "Vector",
    "Vector",
  ][e];
export const styles = {
  Mixed: [1.4, 0.35, 0],
  "East Asia": [1, 0.72, 0],
  Europe: [2, 0.3, 0],
  "North America": [1.5, 0.48, 1],
  Arid: [0, 0.24, 1],
  "South Asia": [0.6, 0.6, 1],
  Tropical: [1.65, 0.84, 1],
  Cold: [2.6, 0.35, 0],
};
export function noise(seed, x, z, s = 0) {
  let n =
    Math.imul(x + 147, 1923743) ^
    Math.imul(z + 331, 737257) ^
    Math.imul(seed, 723457) ^
    Math.imul(s, 913657);
  n = Math.imul(n ^ (n >>> 16), 0x7feb352d);
  n = Math.imul(n ^ (n >>> 15), 0x846ca68b);
  return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
}
// Use role, envelope and seeded variation without binding a region to one material.
export function paletteFor(c, id) {
  if (c.palette) return c.palette;
  if (c.era < 5) return theme(c.era);
  if (
    [
      "factory",
      "works",
      "shop",
      "mine",
      "crane",
      "reactor",
      "engine",
      "assembly",
      "launch",
      "yard",
    ].includes(id)
  )
    return "Foundry";
  if (
    [
      "lab",
      "research",
      "sensor",
      "command",
      "green",
      "solar",
      "relay",
    ].includes(id)
  )
    return "Vector";
  if (["land", "water", "road", "rail", "base", "scape"].includes(id))
    return "Downlink";
  const choice = noise(c.seed, id.length, c.era, 20);
  if (["Cold", "Tropical"].includes(c.style) && choice < 0.6) return "Polar";
  if (["Arid", "South Asia"].includes(c.style) && choice < 0.6)
    return "Ceramic";
  return choice < 0.42 ? "Polar" : choice < 0.88 ? "Ceramic" : "Vector";
}
// Nine shared surface slots. Bake to vertex colours so one instance needs one draw.
export function pen(config) {
  const { lod, era, style, seed } = config,
    parts = [],
    slots = new Set(),
    colors = palettes[config.palette || theme(era)]
      .split(" ")
      .map((c) => new T.Color("#" + c));
  const add = (g, m, x, y, z, rx = 0, ry = 0, rz = 0) => {
    if (!g.index) throw Error("indexed primitive required");
    g.rotateX(rx).rotateY(ry).rotateZ(rz).translate(x, y, z);
    const c = new Float32Array(g.attributes.position.count * 3);
    for (let i = 0; i < c.length; i += 3) colors[m].toArray(c, i);
    const uv = g.attributes.uv;
    for (let i = 0; i < uv.count; i++) {
      const inner = (v) => 1.5 + 13 * Math.min(1, Math.max(0, v));
      uv.setXY(
        i,
        (16 * (m % 3) + inner(uv.getX(i))) / 48,
        (16 * Math.floor(m / 3) + inner(uv.getY(i))) / 48,
      );
    }
    slots.add(m);
    g.setAttribute("color", new T.BufferAttribute(c, 3));
    g.clearGroups();
    parts.push(g);
  };
  const box = (m, x, y, z, w, h, d, ...r) =>
    add(new T.BoxGeometry(w, h, d), m, x, y, z, ...r);
  const cyl = (m, x, y, z, a, b, h, r = 0, n = lod ? 8 : 20, rx = 0) =>
    add(
      new T.CylinderGeometry(a, b, h, lod === 2 ? Math.min(n, 6) : n),
      m,
      x,
      y,
      z,
      rx,
      0,
      r,
    );
  const ball = (m, x, y, z, a, b = a, c = a) =>
    add(
      new T.SphereGeometry(
        1,
        lod === 2 ? 6 : lod ? 8 : 20,
        lod === 2 ? 4 : lod ? 5 : 12,
      ).scale(a, b, c),
      m,
      x,
      y,
      z,
    );
  const rod = (m, a, b, r = 0.08) => {
    const p = V(...a),
      q = V(...b),
      v = q.clone().sub(p),
      g = new T.CylinderGeometry(r, r, v.length(), lod ? 4 : 8);
    g.applyQuaternion(
      new T.Quaternion().setFromUnitVectors(V(0, 1, 0), v.normalize()),
    );
    add(g, m, ...p.lerp(q, 0.5).toArray());
  };
  const ring = (m, x, y, z, r, t, axis = "x") =>
    add(
      new T.TorusGeometry(
        r,
        t,
        lod === 2 ? 4 : lod ? 5 : 10,
        lod === 2 ? 14 : lod ? 20 : 48,
      ),
      m,
      x,
      y,
      z,
      axis === "y" ? rad : 0,
      axis === "x" ? rad : 0,
    );
  function gable(m, x, y, z, w, h, d) {
    // Flat gable ends. Sloped plates form the other two visible surfaces.
    for (let side of [-1, 1]) {
      const g = new T.BufferGeometry();
      g.setAttribute(
        "position",
        new T.Float32BufferAttribute([0, 0, -d / 2, 0, h, 0, 0, 0, d / 2], 3),
      );
      g.setAttribute(
        "uv",
        new T.Float32BufferAttribute([0, 0, 0.5, 1, 1, 0], 2),
      );
      g.setIndex(side > 0 ? [0, 1, 2] : [0, 2, 1]);
      g.computeVertexNormals();
      add(g, m, x + (side * w) / 2, y, z);
    }
  }
  function surface(slot, positions, indices, tones) {
    const geom = new T.BufferGeometry();
    geom.setAttribute("position", new T.Float32BufferAttribute(positions, 3));
    const uv = [];
    for (let j = 0; j < positions.length; j += 3)
      uv.push(0.5 + positions[j] / 300, 0.5 + positions[j + 2] / 300);
    geom.setAttribute("uv", new T.Float32BufferAttribute(uv, 2));
    geom.setIndex(indices);
    geom.computeVertexNormals();
    const normals = geom.attributes.normal;
    for (let i = 0; i < normals.count; i++)
      if (
        normals.getX(i) === 0 &&
        normals.getY(i) === 0 &&
        normals.getZ(i) === 0
      )
        normals.setXYZ(i, 0, 1, 0);
    add(geom, slot, 0, 0, 0);
    if (tones)
      tones.forEach((f, i) => {
        const col = new T.Color("#889668").lerp(new T.Color("#e1d9bf"), f);
        geom.attributes.color.setXYZ(i, col.r, col.g, col.b);
      });
  }
  function finish() {
    const g = mergeGeometries(parts);
    g.userData.slots = [...slots];
    g.computeBoundingBox();
    return g;
  }
  return {
    surface,
    floors: config.floors,
    box,
    cyl,
    ball,
    rod,
    ring,
    gable,
    finish,
    lod,
    era,
    style,
    seed,
    fine: lod === 0,
  };
}
export const ground = {},
  space = {};
export function register(list, group, rows) {
  for (const [id, label, min, build, building] of rows)
    list[id] = {
      id,
      label,
      group,
      min,
      build,
      building: building ? "building." + building : null,
    };
}
