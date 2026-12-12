import { populate, sites } from "./gis.js";
import { align, socket } from "./transforms.js";
export { socket };
import { V, rad, ground, space, styles, palettes, noise } from "./kit.js";
import "./ground.js";
import "./space.js";
export const library = { ...ground, ...space };
Object.defineProperty(library, "scape", {
  value: { label: "지형과 교통망", group: "지형" },
});
export function gisCity(site, c = {}) {
  const d = typeof site === "string" ? sites[site] : site;
  return populate(scene(d.name || "local", "city", { era: 4, ...c }), d, node);
}
export const defaults = {
  era: 4,
  seed: 1836,
  lod: 0,
  style: "Mixed",
  palette: "",
  floors: 0,
  population: 650000,
  density: 0.77,
  industry: 0.45,
  port: true,
  road: true,
  rail: true,
  coast: 6,
  river: -3,
  slopeLimit: 0.28,
  closed: [],
  removed: [],
  terrain: {},
};
export function check(c) {
  for (let [k, a, b] of [
    ["era", 1, 6],
    ["seed", 0, 2147483647],
    ["lod", 0, 2],
    ["floors", 0, 40],
    ["population", 0, 1e10],
    ["density", 0, 1],
    ["industry", 0, 1],
    ["coast", 2, 8],
    ["river", -7, -1],
    ["slopeLimit", 0, 1],
  ])
    if (
      !Number.isFinite(c[k]) ||
      c[k] < a ||
      c[k] > b ||
      (!["density", "industry", "slopeLimit"].includes(k) &&
        !Number.isInteger(c[k]))
    )
      throw Error("Invalid " + k);
  if (
    !Object.hasOwn(styles, c.style) ||
    (c.palette && !Object.hasOwn(palettes, c.palette))
  )
    throw Error("Invalid palette/style");
  if (!c.terrain || !Array.isArray(c.closed) || !Array.isArray(c.removed))
    throw Error("Invalid terrain / history");
  for (let cell of Object.values(c.terrain))
    for (let k of ["height", "slope"])
      if (k in cell && (!Number.isFinite(cell[k]) || Math.abs(cell[k]) > 50))
        throw Error("Invalid " + k);
}
export const node = (key, id, x = 0, y = 0, z = 0, yaw = 0) => ({
  key,
  id,
  pos: [x, y, z],
  yaw,
  pitch: 0,
  roll: 0,
  scale: [1, 1, 1],
});
export function scene(name, family, c = {}) {
  c = { ...defaults, ...c };
  check(c);
  return { format: "ets.visual/1", name, family, c, nodes: [], links: [] };
}
export function single(id, c = {}) {
  let s = scene(id, space[id] ? "space" : "ground", c);
  s.nodes.push(node("n0", id));
  return s;
}
export function attach(s, key, k, id, other = "aft", twist = 0) {
  let a = socket(
      s.nodes.find((t) => t.key === key),
      k,
    ),
    name = unique(s),
    b = node(name, id);
  const mate = socket(b, other);
  if (
    !a ||
    !mate ||
    !a.accepts.includes(mate.type) ||
    !mate.accepts.includes(a.type) ||
    !a.families.includes(space[id].group)
  )
    throw Error("소켓 유형 불일치");
  if (s.links.some((l) => l.some(([u, v]) => u === key && v === k)))
    throw Error("이미 사용 중인 소켓");
  align(
    s,
    s.nodes.find((n) => n.key === key),
    k,
    b,
    other,
    twist,
  );
  s.nodes.push(b);
  s.links.push([
    [key, k],
    [name, other],
  ]);
  return b;
}
export function unique(s) {
  let i = s.nodes.length;
  while (s.nodes.some((n) => n.key === "n" + i)) i++;
  return "n" + i;
}
export function remove(s, key) {
  s.nodes = s.nodes.filter((n) => n.key !== key);
  s.links = s.links.filter((l) => !l.some(([k]) => k === key));
}
export const recipes = {
  satellite: ["초기 인공위성", 4, "sphere antenna"],
  pioneer: ["초기 유인선", 4, "vessel capsule"],
  orbital: [
    "초기 모듈 정거장",
    4,
    "lock hab hub dock",
    { 2: ["array", "array"] },
  ],
  freight: ["현대 화물선", 5, "tail cargo hub dock", { 2: ["array", "array"] }],
  crew: [
    "현대 유인선",
    5,
    "mount hub command capsule",
    { 1: ["array", "array"] },
  ],
  discovery: [
    "대형 연구 정거장",
    5,
    "dock hub hab research hub green hab hub dock",
    {
      1: ["array", "array"],
      4: ["truss labPod sensor", "truss research dock"],
      7: ["radiator", "radiator"],
    },
  ],
  lunar: [
    "달 표면 거주지",
    5,
    "pad habitat hatch",
    { 1: ["relay", "solarBase"] },
  ],
  mars: [
    "화성 정착지",
    5,
    "pad habitat dome habitat works",
    {
      1: ["solarBase", "surfaceCargo"],
      2: ["hatch", "relay"],
      3: ["solarBase", "surfaceCargo"],
    },
  ],
  asteroid: [
    "소행성 채굴 거점",
    5,
    "pad mine works surfaceCargo",
    { 1: ["relay", "solarBase"] },
  ],
  transit: [
    "심우주 수송선",
    6,
    "engine mount depotPod hub truss wheel passage command dock",
    { 3: ["radiator", "radiator"] },
  ],
  yard: [
    "미래 산업 정거장",
    6,
    "dock hub shop hub truss reactor hub shop hub dock",
    {
      1: ["array", "array"],
      3: ["berth arm", "berth dock"],
      6: ["radiator", "radiator"],
      8: ["array", "array"],
    },
  ],
  torus: [
    "회전형 인공 거주지",
    6,
    "lock hub truss wheel green wheel truss hub dock",
    { 1: ["array", "array"], 7: ["radiator", "radiator"] },
  ],
};
export function assembly(name, options = {}) {
  const [, era, line, branches = {}] = recipes[name],
    ids = line.split(" "),
    s = single(ids[0], { era, ...options });
  s.name = name;
  const reverse = ["dock", "engine"].includes(ids[0]);
  if (reverse) s.nodes[0].yaw = 180;
  const spine = [s.nodes[0]];
  for (let id of ids.slice(1))
    spine.push(
      attach(
        s,
        spine.at(-1).key,
        reverse && spine.length === 1 ? "aft" : "bow",
        id,
      ),
    );
  for (let [i, paths] of Object.entries(branches))
    paths.forEach((path, j) => {
      let n = spine[i],
        k = j ? "starboard" : "port";
      for (let id of path.split(" ")) {
        n = attach(s, n.key, k, id);
        k = "bow";
      }
    });
  return s;
}
export const eras = [
  ["증기와 벽돌", "house barn factory station port"],
  ["전력과 산업", "tower factory grid warehouse crane"],
  ["기계화와 항공", "hangar terminal fuel factory launch"],
  ["현대 우주 개발", "tower cooler lab control launch"],
  ["자동화와 수송", "factory wind solar assembly landing"],
  ["미래 산업", "tower tower lab factory launch"],
];
export function district(era, c = {}) {
  const s = scene("era" + era, "ground", { ...c, era });
  eras[era - 1][1].split(" ").forEach((id, i) => {
    let n = node("b" + i, id, (i - 2) * 13);
    n.variant = i;
    s.nodes.push(n, node("pad" + i, "base", (i - 2) * 13, -0.44));
    s.nodes.at(-1).scale = [1.56, 1, 1.7];
  });
  return s;
}
export const stages = [
  "취락",
  "소도시",
  "산업 도시",
  "대도시",
  "고밀도 도시",
  "자동화 도시",
  "쇠퇴",
];
export function growth(i, c = {}) {
  return city(
    {
      ...c,
      era: Math.min(6, i),
      population: [0, 6000, 46000, 160000, 540000, 2200000, 5000000, 140000][i],
      density: [0, 0.38, 0.49, 0.63, 0.74, 0.86, 0.97, 0.46][i],
      ...(i === 7 ? { closed: ["2,1"], removed: ["1,1"] } : {}),
    },
    "growth" + i,
  );
}
export function city(c = {}, name = "city") {
  const s = scene(name, "city", c);
  c = s.c;
  const { seed, era, coast, river, terrain } = c,
    rand = (x, z, k) => noise(seed, x, z, k);
  const reach = 1.45 + Math.log10(1 + c.population / 7000) * 2.7 + era * 0.22;
  s.cells = [];
  s.routes = [];
  const cell = (x, z) => terrain[x + "," + z] || {};
  const elev = (x, z) =>
    cell(x, z).height ??
    1.2 +
      Math.max(0, -x - 4) * 0.66 +
      Math.max(0, z - 3) * 0.48 +
      (x === 0 || z === 0 || z === -2 ? 0 : rand(x, z, 7) * 0.55);
  const wet = (x, z) => x >= coast || x === river || cell(x, z).water;
  const level = (x, z) => (wet(x, z) ? 1.2 : elev(x, z));
  for (let z = -6; z <= 6; z++)
    for (let x = -8; x <= 8; x++) {
      let key = x + "," + z,
        water = !!wet(x, z),
        h = water ? 0 : elev(x, z),
        d = Math.hypot(x, z);
      const slope =
        cell(x, z).slope ??
        (z <= -4 && x < -4
          ? 0.46
          : Math.max(
              ...[
                [1, 0],
                [-1, 0],
                [0, 1],
                [0, -1],
              ].map(
                ([a, b]) => Math.abs(level(x + a, z + b) - level(x, z)) / 12,
              ),
            ));
      let tile = node("t" + key, water ? "water" : "land", x * 12, h, z * 12);
      tile.scale[1] = Math.max(0.2, h + 2);
      s.nodes.push(tile);
      let entry = { key, water, h, slope, zone: "vacant" };
      s.cells.push(entry);
      function place(id, zone, y = h, yaw = 0) {
        entry.zone = zone;
        entry.id = id;
        const n = node(key, id, x * 12, y, z * 12, yaw);
        n.zone = zone;
        s.nodes.push(n);
        return n;
      }
      const harbor = c.port && x === coast && z === 0;
      const road =
          c.road &&
          ((z === 0 && x < coast) || (x === 0 && (!c.rail || z !== -2))),
        track = c.rail && z === -2 && x < coast;
      if (harbor) {
        place("port", "harbor", 0.76, 90);
        continue;
      }
      if (road || track) {
        const vertical = x === 0 && z !== 0 && !track;
        const a = vertical ? 0 : 1,
          b = vertical ? 1 : 0;
        const lo = (level(x - a, z - b) + level(x, z)) / 2,
          hi = (level(x + a, z + b) + level(x, z)) / 2;
        let n = place(
          track
            ? water
              ? "viaduct"
              : x === 0 && c.road
                ? "crossing"
                : "rail"
            : water
              ? "bridge"
              : x === 0 && z === 0
                ? "cross"
                : slope > c.slopeLimit
                  ? "tunnel"
                  : "road",
          track ? "rail" : "road",
          (lo + hi) / 2,
          vertical ? -90 : 0,
        );
        n.grade = (hi - lo) / 12;
        // Align the underlying land with the deck so uphill segments stay visible.
        if (!water) {
          tile.pos[1] = n.pos[1];
          tile.grade = n.grade / tile.scale[1];
          tile.yaw = n.yaw;
        }
        s.routes.push({ key, vertical, lo, hi, x, z });
        continue;
      }
      if (water || slope > c.slopeLimit || c.removed.includes(key)) {
        entry.zone = water
          ? "water"
          : slope > c.slopeLimit
            ? "steep"
            : "removed";
        continue;
      }
      if (c.rail && x === 1 && z === -1) {
        place("station", "station", h, 180);
        continue;
      }
      if (c.closed.includes(key)) {
        place("warehouse", "closed").scale[1] = 0.53;
        continue;
      }
      if (
        d > reach ||
        rand(x, z, 1) >
          Math.min(1, c.density + 0.027 * era + (d <= 2 ? 0.52 : 0))
      )
        continue;
      let [zone, id] =
        x === -1 && z === 1
          ? ["civic", era >= 3 ? "lab" : "tower"]
          : d < 2.3
            ? ["center", "tower"]
            : x >= coast - 1 && c.port
              ? ["harbor-side", "warehouse"]
              : z <= -3 && rand(x, z, 3) < c.industry
                ? [
                    "industry",
                    era >= 3 && rand(x, z, 5) > 0.65 ? "cooler" : "factory",
                  ]
                : d > reach * 0.79
                  ? [
                      "agriculture",
                      rand(x, z, 5) < 0.5
                        ? "field"
                        : era >= 2
                          ? "glass"
                          : "barn",
                    ]
                  : z === -1
                    ? ["commerce", "tower"]
                    : d > reach * 0.64
                      ? ["outskirts", "house"]
                      : ["housing", "house"];
      const n = place(id, zone, h, Math.floor(rand(x, z, 9) * 4) * 90);
      n.variant = Math.floor(rand(x, z, 11) * 4);
      n.scale[1] = 0.82 + rand(x, z, 13) * 0.39;
    }
  return s;
}

export function inclined() {
  const s = single("hub", { era: 6 });
  s.name = "inclined";
  const arm = attach(s, "n0", "zenith", "truss", "aft", 32);
  attach(s, arm.key, "bow", "array", "aft", 17);
  attach(s, "n0", "nadir", "radiator", "aft", -24);
  attach(s, "n0", "bow", "hab");
  attach(s, "n0", "aft", "dock");
  return s;
}
