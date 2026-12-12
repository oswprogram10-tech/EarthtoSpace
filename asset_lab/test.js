import { gisCity } from "./scenes.js";
import { sites, projection } from "./gis.js";
import { visibleDensity } from "./visibility.js";
import { PerspectiveCamera } from "three";
import { moveBranch, rejoin, snapNearest } from "./transforms.js";
import { inclined } from "./scenes.js";
import { csv } from "./node-io.js";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  recipes,
  assembly,
  district,
  growth,
  library,
  single,
  attach,
  remove,
  node,
  city,
  socket,
} from "./scenes.js";
import { ground, space, styles } from "./kit.js";
import { compile, encode } from "./model.js";
import validator from "gltf-validator";
const results = [];
async function test(name, fn) {
  await fn();
  results.push({ name, result: "PASS" });
  console.log("PASS", name);
}
function inspect(s, fn) {
  let m = compile(s);
  try {
    fn(m);
  } finally {
    m.dispose();
  }
}
const bad = (s, text) =>
  inspect(s, (m) =>
    assert(
      m.errors.some((e) => e.startsWith(text)),
      m.errors.join(" "),
    ),
  );
const clean = (s) => inspect(s, (m) => assert.deepEqual(m.errors, [], s.name));
await test("complete catalog, UV, unit normals, finite positions, pivot and bounds at three levels", () => {
  for (let id in library)
    for (let lod = 0; lod < 3; lod++)
      inspect(single(id, { lod }), (m) => {
        let g = [...m.cache.values()][0],
          a = g.attributes;
        for (let k of ["normal", "uv", "position", "color"]) {
          assert.equal(a[k].count, a.position.count);
          assert(a[k].array.every(Number.isFinite));
        }
        for (let i = 0; i < a.normal.count; i++)
          assert(
            Math.abs(
              Math.hypot(a.normal.getX(i), a.normal.getY(i), a.normal.getZ(i)) -
                1,
            ) < 0.002,
            id,
          );
        if (
          !["water", "land"].includes(id) &&
          (ground[id] || space[id]?.surface)
        )
          assert(m.bounds.min.y >= -0.001, id);
        if (space[id]) {
          let h = space[id].length / 2;
          assert(
            m.bounds.max.x <= h + 0.001 && m.bounds.min.x >= -h - 0.001,
            id,
          );
        }
      });
});
await test("assemblies, districts, city stages and JSON round-trip", () => {
  for (let s of [
    ...Object.keys(recipes).map((x) => assembly(x)),
    ...Array.from({ length: 6 }, (_, i) => district(i + 1)),
    ...Array.from({ length: 7 }, (_, i) => growth(i + 1)),
  ]) {
    for (let lod = 0; lod < 3; lod++) {
      s.c.lod = lod;
      clean(JSON.parse(JSON.stringify(s)));
    }
  }
});
await test("same seed binary GLB + glTF conversion", async () => {
  let models = [
    compile(growth(3), false),
    compile(JSON.parse(JSON.stringify(growth(3))), false),
  ];
  const bytes = await encode(models[0]);
  assert.deepEqual(bytes, await encode(models[1]));
  for (let data of [bytes, await encode(models[1], false)])
    assert.equal((await validator.validateBytes(data)).issues.numErrors, 0);
  for (let m of models) m.dispose();
});
await test("real registry subset and all candidate IDs", () => {
  const b = readFileSync("../game/core/buildings.py", "utf8"),
    t = readFileSync("../game/space/tech.py", "utf8");
  const ids = [
    ...b.matchAll(/"(building\.\w+)": BuildingConstructionSpec\(/g),
  ].map((x) => x[1]);
  assert.equal(ids.length, 16);
  assert.equal([...t.matchAll(/TechDefinition\(\d+, "tech\./g)].length, 20);
  for (let m of Object.values(library))
    if (m.building) assert(ids.includes(m.building));
});
await test("occupied and incompatible sockets, remove edges", () => {
  let s = single("hub");
  let n = attach(s, "n0", "port", "array");
  assert.throws(() => attach(s, "n0", "port", "arm"));
  assert.throws(() => attach(s, "n0", "bow", "mine"));
  clean(s);
  remove(s, n.key);
  assert.equal(s.links.length, 0);
  clean(s);
});
await test("moved, rotated, blocked, disconnected and missing nodes", () => {
  let s = assembly("pioneer");
  s.nodes[1].yaw = 90;
  bad(s, "direction");
  bad(s, "gap");
  s = single("dock");
  s.nodes.push(node("extra", "arm", 4));
  bad(s, "blocked");
  bad(s, "detached");
  s.nodes[1].pos = [0, 0, 0];
  bad(s, "overlap");
  s = assembly("discovery");
  s.nodes.pop();
  bad(s, "broken");
  bad(single("missing"), "missing");
});
await test("water, slope, demolition, altered road and illegal placement", () => {
  let s = city({
    terrain: { "1,1": { water: true }, "2,1": { slope: 0.7 } },
    density: 1,
  });
  clean(s);
  assert(!s.nodes.some((n) => ["1,1", "2,1"].includes(n.key)));
  s.nodes.find((n) => n.zone === "road").pos[1] += 1;
  bad(s, "surface");
  s.nodes.find((n) => n.zone === "center").pos[0] = -36;
  bad(s, "terrain");
  s = growth(7);
  assert(!s.nodes.some((n) => n.key === "1,1"));
  assert(s.nodes.some((n) => n.zone === "closed"));
});
await test("scaled terrain meets both road endpoints", () => {
  const s = growth(4);
  inspect(s, (m) => {
    for (let route of s.routes) {
      const tile = s.nodes.find((n) => n.key === "t" + route.key);
      if (tile.id === "water") continue;
      const mesh = m.root.children.find((o) =>
        o.userData.keys.includes(tile.key),
      );
      const pos = mesh.geometry.getAttribute("position");
      for (let x of [-6, 6]) {
        let top = -Infinity;
        for (let i = 0; i < pos.count; i++)
          if (pos.getX(i) === x)
            top = Math.max(top, pos.getY(i) * tile.scale[1] + tile.pos[1]);
        assert(Math.abs(top - (x < 0 ? route.lo : route.hi)) < 1e-5, route.key);
      }
    }
  });
});
await test("stable parcels and seeded variants", () => {
  let a = growth(3),
    b = growth(6);
  assert.deepEqual(a, growth(3));
  assert.notDeepEqual(a, growth(3, { seed: 927 }));
  for (let n of a.nodes) {
    let o = b.nodes.find((t) => t.key === n.key);
    if (o) assert.deepEqual(n.pos, o.pos);
  }
  for (let style of Object.keys(styles))
    clean(single("house", { style, era: 2 }));
});
await test("invalid inputs", () => {
  for (let c of [
    { era: 0 },
    { lod: 4 },
    { density: -1 },
    { seed: NaN },
    { floors: 1000 },
    { style: "x" },
    { terrain: { a: { height: Infinity } } },
  ])
    assert.throws(() => city(c));
  let s = single("hub");
  s.nodes[0].scale[2] = 0;
  assert.throws(() => compile(s));
});
await test("instancing and shared material", () =>
  inspect(city(), (m) => {
    assert(m.root.children.length < m.boxes.size / 2);
    assert(m.root.children.every((n) => n.material === m.material));
  }));
await test("rotated 3D assembly, twist, oriented bounds and branch repair", () => {
  const s = inclined();
  clean(s);
  moveBranch(s, s.nodes[0], {
    pitch: 37.5,
    yaw: 78.2,
    roll: -46,
    pos: [-4, 9, 10],
  });
  clean(s);
  for (const [[a, k], [b, l]] of s.links) {
    const anchor = socket(
        s.nodes.find((n) => n.key === a),
        k,
      ),
      tip = socket(
        s.nodes.find((n) => n.key === b),
        l,
      );
    assert(anchor.point.distanceTo(tip.point) < 1e-7);
    assert(anchor.dir.dot(tip.dir) < -0.999999);
  }
  moveBranch(s, s.nodes[1], { pos: [20, 20, 20], roll: 12 });
  bad(s, "gap");
  rejoin(s, s.nodes[1], 32);
  clean(s);
  const copy = JSON.parse(JSON.stringify(s));
  clean(copy);
  copy.nodes[1].pitch = NaN;
  assert.throws(() => compile(copy));
});
await test("atlas embedded once and unique far profiles", async () => {
  for (let id of [
    "factory",
    "wheel",
    "wind",
    "tower",
    "cooler",
    "launch",
    "array",
  ]) {
    const m = compile(single(id, { lod: 2 }), false);
    assert(m.triangles > 12, id);
    const json = JSON.parse(new TextDecoder().decode(await encode(m, false)));
    assert.equal(json.images.length, 1);
    assert.equal(json.textures.length, 1);
    m.dispose();
  }
});
await test("DEM projection, dry parcels, continuous curved transport and rejection", () => {
  for (const name in sites) {
    const s = gisCity(name);
    clean(s);
    assert(s.nodes.length > 50);
    assert(s.junctions.length > 0, name);
    for (const road of s.network)
      for (let i = 1; i < road.chain.length; i++) {
        const a = road.chain[i - 1],
          b = road.chain[i];
        assert(Math.hypot(a.x - b.x, a.z - b.z) < 2);
      }
    const { i, x, z } = s.junctions[0];
    s.network[i].chain.find((a) => a.x === x && a.z === z).y += 2;
    bad(s, "junction");
  }
  assert(gisCity("river").network.some((l) => l.chain.some((p) => p.wet)));
  assert(gisCity("mountain").rejected.slope > 0);
  const d = structuredClone(sites.plain);
  d.routes = {
    type: "FeatureCollection",
    features: [
      {
        type: "Feature",
        properties: { kind: "rail" },
        geometry: { type: "LineString", coordinates: [d.nw, d.se] },
      },
    ],
  };
  clean(gisCity(d));
  d.heights[0][0] = null;
  assert.throws(() => projection(d));
});
await test("camera density changes visible prefix without mutating state", () => {
  const s = gisCity("river"),
    original = JSON.stringify(s),
    camera = new PerspectiveCamera(35, 1, 0.1, 5000);
  inspect(s, (m) => {
    camera.position.z = 1500;
    const far = visibleDensity(m, camera, 600);
    camera.position.z = 70;
    const near = visibleDensity(m, camera, 600);
    assert(near.visible > far.visible);
    assert.equal(near.total, near.visible);
    assert.equal(original, JSON.stringify(s));
  });
});
await test("free branch snaps once to compatible vacant socket and preserves children", () => {
  const s = single("hub"),
    b = node("extra", "truss", 18);
  s.nodes.push(b);
  attach(s, "extra", "bow", "array");
  bad(s, "detached");
  snapNearest(s, b, 26);
  clean(s);
  assert.equal(s.links.length, 2);
  assert.throws(() => snapNearest(s, b));
  assert.throws(() => snapNearest(s, s.nodes[0]));
});
csv("out/review/FUNCTIONAL_TESTS.csv", results);
let rows = [];
for (let i = 0; i <= 100; i++) {
  let m = compile(
    growth((i % 7) + 1, {
      seed: i,
      lod: i % 3,
      palette: i % 2 ? "Vector" : "Copperplate",
    }),
  );
  m.dispose();
  m = null;
  if (i % 10 === 0) {
    global.gc?.();
    rows.push({
      iteration: i,
      ...process.memoryUsage(),
      explicit_gc: !!global.gc,
    });
  }
}
csv("out/review/REPEAT_MEMORY.csv", rows);
