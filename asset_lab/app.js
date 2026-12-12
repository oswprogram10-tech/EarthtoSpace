import { visibleDensity } from "./visibility.js";
import { labels } from "./gis.js";
import { gisCity } from "./scenes.js";
import { moveBranch, rejoin, snapNearest } from "./transforms.js";
import * as T from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { V, ground, space, styles, palettes, theme, rad } from "./kit.js";
import {
  library,
  inclined,
  single,
  city,
  growth,
  assembly,
  district,
  eras,
  stages,
  recipes,
  socket,
  attach,
  unique,
  node,
  remove,
} from "./scenes.js";
import { compile, encode, manifest } from "./model.js";
const $ = (id) => document.getElementById(id),
  main = document.querySelector("main"),
  renderer = new T.WebGLRenderer({
    antialias: true,
    preserveDrawingBuffer: true,
    alpha: true,
  });
main.append(renderer.domElement);
const world = new T.Scene(),
  camera = new T.PerspectiveCamera(35, 1, 0.03, 4000),
  orbit = new OrbitControls(camera, renderer.domElement);
let s,
  m,
  selected,
  mode = 0,
  helper = new T.Group(),
  grid = new T.GridHelper(200, 40, 0x7f969f, 0x778990);
grid.material.transparent = true;
grid.material.opacity = 0.23;
grid.visible = false;
const key = new T.DirectionalLight(0xfff6de, 2.28),
  rim = new T.DirectionalLight(0xb9d7ff, 1.69);
key.position.set(6, 10, 5);
rim.position.set(-6, 4, -7);
world.add(
  new T.HemisphereLight(0xffffff, 0xc1cbe2, 1.44),
  key,
  rim,
  grid,
  helper,
);
function draw() {
  camera.near = Math.max(0.01, camera.position.distanceTo(orbit.target) / 100);
  camera.far = Math.max(4000, camera.near * 500);
  camera.updateProjectionMatrix();
  if (s?.family === "city") {
    const { visible, total } = visibleDensity(
      m,
      camera,
      main.clientHeight,
      $("adaptive").checked,
    );
    $("sub").textContent =
      "표시  " +
      visible +
      " / " +
      total +
      "  ·  " +
      (s.gis ? "DEM  /  해석 배치" : "시험 격자");
  }
  renderer.render(world, camera);
}
orbit.addEventListener("change", draw);
$("adaptive").onchange = draw;
function resize() {
  renderer.setPixelRatio(Math.min(2, devicePixelRatio));
  renderer.setSize(main.clientWidth, main.clientHeight, false);
  camera.aspect = main.clientWidth / main.clientHeight;
  camera.updateProjectionMatrix();
  draw();
}
new ResizeObserver(resize).observe(main);
resize();
function fit() {
  let size = m.bounds.getSize(V()),
    c = m.bounds.getCenter(V()),
    dist =
      Math.max(size.y, size.z * 0.86, size.x / camera.aspect) * 2.22 +
      size.length() * 0.23;
  orbit.target.copy(c);
  camera.position
    .copy(c)
    .addScaledVector(
      (s.family === "city"
        ? V(0.43, 1.1, 1.1)
        : s.family === "space"
          ? V(0.56, 0.52, 1)
          : V(0.62, 0.51, 1)
      ).normalize(),
      dist,
    );
  orbit.update();
  draw();
}
const options = (id, list) =>
  $(id).replaceChildren(...list.map(([v, t]) => new Option(t, v)));
for (let k of ["filter", "era"])
  for (let i = 1; i <= 6; i++) $(k).add(new Option("Era " + i, i));
for (let k of ["style", "palette"])
  for (let v of Object.keys(k === "style" ? styles : palettes))
    $(k).add(new Option(v, v));
const catalogs = [
  [
    ...Object.entries(recipes).map(([id, [label, e]]) => [
      id,
      label,
      e,
      "우주 조립",
      () => assembly(id),
    ]),
    ["inclined", "입체 연구 노드", 6, "우주 조립", inclined],
    ...eras.map(([label], i) => [
      "era" + (i + 1),
      label,
      i + 1,
      "시대별 시설",
      () => district(i + 1),
    ]),
  ],
  ...[ground, space].map((lib) =>
    Object.values(lib).map(({ id, label, group, min }) => [
      id,
      label,
      min,
      group,
      () => single(id, { era: min }),
    ]),
  ),
  [
    ...stages.map((t, i) => [
      "growth" + (i + 1),
      t,
      Math.min(6, i + 1),
      "성장 단계",
      () => growth(i + 1),
    ]),
    ...Object.entries(labels).map(([id, label]) => [
      id,
      label,
      4,
      "실제 표고 · 시각 시안",
      () => gisCity(id),
    ]),
  ],
];
function list() {
  let count = 0,
    items = catalogs[mode],
    f = $("family").value;
  $("list").replaceChildren();
  for (let group of new Set(items.map((a) => a[3]))) {
    let rows = items.filter(
      ([id, label, e, g]) =>
        g === group &&
        (!f || f === g) &&
        (!+$("filter").value ||
          +$("filter").value === e ||
          ([1, 2].includes(mode) && e < +$("filter").value)) &&
        [id, label, g]
          .join(" ")
          .toLowerCase()
          .includes($("query").value.toLowerCase()),
    );
    if (!rows.length) continue;
    const h = document.createElement("h4");
    h.textContent = group;
    $("list").append(h);
    for (let [id, label, e, g, make] of rows) {
      let b = document.createElement("button");
      b.innerHTML =
        "<i>" +
        ["◇", "▤", "⬡", "▥"][mode] +
        "</i>" +
        label +
        "<small>E" +
        e +
        "</small>";
      b.classList.toggle("active", s?.name === id);
      b.onclick = () => {
        let t = make();
        if ([1, 2].includes(mode) && +$("filter").value)
          t.c.era = +$("filter").value;
        load(t);
      };
      $("list").append(b);
      count++;
    }
  }
  $("count").textContent = count + " 항목";
}
function tab(i) {
  mode = i;
  [...$("mode").children].forEach((b, j) => {
    b.onclick = () => tab(j);
    b.classList.toggle("active", i === j);
  });
  options("family", [
    ["", "전체 계열"],
    ...[...new Set(catalogs[i].map((a) => a[3]))].map((g) => [g, g]),
  ]);
  $("query").value = "";
  $("filter").value = 0;
  list();
}
$("filter").onchange = $("family").onchange = $("query").oninput = list;
function clearHelper() {
  for (let obj of helper.children) {
    obj.geometry.dispose();
    obj.material.dispose();
  }
  helper.clear();
}
const current = () => s.nodes.find((n) => n.key === selected);
function updateSelection(outline = true) {
  clearHelper();
  const n = current(),
    b = m.boxes.get(selected);
  $("parts").value = selected;
  if (outline) helper.add(new T.Box3Helper(b, 0x36dabb));
  for (let err of m.errors)
    for (let k of err.split(" ").slice(1))
      if (m.boxes.has(k))
        helper.add(new T.Box3Helper(m.boxes.get(k), 0xff5844));
  $("stageid").textContent = n.key;
  for (let [i, k] of ["x", "y", "z"].entries()) $(k).value = n.pos[i];
  $("yaw").value = n.yaw;
  $("pitch").value = n.pitch || 0;
  $("roll").value = n.roll || 0;
  $("spatial").hidden = s.family !== "space";
  $("realign").disabled = !s.links.some(([, b]) => b[0] === n.key);
  $("nearest").disabled = n === s.nodes[0] || !$("realign").disabled;
  $("scale").value = n.scale[0];
  const ports = space[n.id]?.sockets || [];
  options(
    "socket",
    ports.map((a) => [
      a.id,
      a.id +
        (s.links.some((l) => l.some(([u, k]) => u === selected && k === a.id))
          ? " •"
          : ""),
    ]),
  );
  if ($("pins").checked)
    for (let a of ports) {
      const u = socket(n, a.id),
        dot = new T.Mesh(
          new T.SphereGeometry(0.25),
          new T.MeshBasicMaterial({ color: 0xffb452, depthTest: false }),
        );
      dot.position.copy(u.point);
      dot.renderOrder = 3;
      helper.add(dot);
    }
  draw();
}
function mates() {
  options(
    "mate",
    (space[$("add").value]?.sockets || []).map((a) => [a.id, a.id]),
  );
  $("mate").value = "aft";
}
const props = [
  "era",
  "seed",
  "lod",
  "palette",
  "style",
  "floors",
  "population",
  "density",
  "industry",
  "port",
  "rail",
  "road",
];
const back = [],
  forward = [],
  storageKey = "ets.visual.lab02.recovery";
function persist() {
  try {
    localStorage.setItem(storageKey, JSON.stringify({ s, selected }));
    $("autosave").textContent = "자동 저장됨";
  } catch {
    $("autosave").textContent = "저장 공간 부족 · JSON 저장 필요";
  }
}
function historyStep(source, dest) {
  if (!source.length) return;
  let frame = source.at(-1),
    old = { s, selected };
  load(frame.s, true, frame.selected, false);
  dest.push(old);
  source.pop();
  persist();
}
$("undo").onclick = guard(() => historyStep(back, forward));
$("redo").onclick = guard(() => historyStep(forward, back));
$("restore").onclick = guard(() => {
  const frame = JSON.parse(localStorage.getItem(storageKey));
  if (!frame) throw Error("자동 저장 기록이 없습니다");
  load(frame.s, true, frame.selected);
});
function load(t, reset = true, k = null, record = true) {
  if (t.format !== "ets.visual/1") throw Error("ets.visual/1 JSON 필요");
  let next = compile(t);
  if (m && record) {
    back.push({ s, selected });
    if (back.length > 35) back.shift();
    forward.length = 0;
  }
  if (m) {
    world.remove(m.root);
    m.dispose();
  }
  s = t;
  m = next;
  world.add(m.root);
  selected =
    k && m.boxes.has(k)
      ? k
      : (
          s.nodes.find((n) => n.zone === "center") ||
          s.nodes.find((n) => n.id !== "scape") ||
          s.nodes[0]
        ).key;
  let orbital = s.family === "space";
  main.classList.toggle("earth", !orbital);
  $("ground").hidden = orbital;
  $("city").hidden = s.family !== "city";
  $("connections").hidden = $("snap").hidden = !orbital;
  for (let id of props)
    $(id)[typeof s.c[id] === "boolean" ? "checked" : "value"] = s.c[id];
  $("title").textContent =
    catalogs.flat().find((a) => a[0] === s.name)?.[1] || s.name;
  $("stage").textContent = s.family.toUpperCase() + "   /   ERA 0" + s.c.era;
  $("sub").textContent =
    (
      s.c.palette || (s.c.era >= 5 ? "Role mix" : theme(s.c.era))
    ).toUpperCase() +
    "    ·    " +
    s.nodes.length +
    " MODULES";
  $("status").textContent = m.errors.length
    ? "⚠ " + m.errors.length + " 오류"
    : "● 검증 통과";
  $("status").style.color = m.errors.length ? "#ffa77a" : "";
  $("notice").textContent = m.errors.slice(0, 10).join("\n");
  $("stats").textContent =
    "LOD " +
    s.c.lod +
    "     " +
    m.triangles.toLocaleString() +
    " TRI     " +
    (m.memory / 1048576).toFixed(2) +
    " MiB MESH     " +
    m.root.children.length +
    " BATCH";
  options(
    "parts",
    s.nodes
      .filter((n) => n.id !== "scape")
      .map((n) => [n.key, n.key + "   " + (library[n.id]?.label || n.id)]),
  );
  if (reset) {
    options(
      "add",
      Object.values(orbital ? space : ground).map((a) => [
        a.id,
        a.group + " · " + a.label,
      ]),
    );
    mates();
    list();
    fit();
  }
  updateSelection(!reset);
  if (record) persist();
}
function guard(fn) {
  return async () => {
    try {
      await fn();
    } catch (e) {
      $("notice").textContent = e.message;
    }
  };
}
function edit(fn) {
  return guard(() => {
    let t = structuredClone(s);
    let pick = fn(
      t,
      t.nodes.find((n) => n.key === selected),
    );
    load(t, false, pick ?? selected);
  });
}
for (let id of props)
  $(id).onchange = edit((t) => {
    t.c[id] =
      typeof t.c[id] === "number"
        ? +$(id).value
        : typeof t.c[id] === "boolean"
          ? $(id).checked
          : $(id).value;
    if (
      t.family === "city" &&
      !["lod", "palette", "style", "floors"].includes(id)
    )
      Object.assign(t, t.gis ? gisCity(t.gis, t.c) : city(t.c, t.name));
  });
for (let [i, k] of ["x", "y", "z"].entries())
  $(k).onchange = edit((t, n) => {
    const pos = [...n.pos];
    pos[i] = +$(k).value;
    moveBranch(t, n, { pos }, $("branch").checked);
  });
$("scale").onchange = edit((t, n) => {
  n.scale = n.scale.map(() => +$("scale").value);
});
for (let id of ["pitch", "yaw", "roll"])
  $(id).onchange = edit((t, n) => {
    moveBranch(t, n, { [id]: +$(id).value }, $("branch").checked);
  });
$("method").onchange = () => {
  $("twist").disabled = $("method").value === "ortho";
};
const twist = () => ($("twist").disabled ? 0 : +$("twist").value);
$("nearest").onclick = edit((t, n) => snapNearest(t, n, twist()));
$("realign").onclick = edit((t, n) => {
  rejoin(t, n, twist());
});
$("turn").onclick = edit((t, n) => {
  moveBranch(t, n, { yaw: n.yaw + 90 }, $("branch").checked);
});
$("del").onclick = edit((t) => {
  remove(t, selected);
});
$("parts").onchange = () => {
  selected = $("parts").value;
  updateSelection();
};
$("pins").onchange = () => updateSelection();
$("add").onchange = mates;
$("free").onclick = edit((t, n) => {
  let k = unique(t);
  t.nodes.push(node(k, $("add").value, m.bounds.max.x + 7, n.pos[1], n.pos[2]));
  return k;
});
$("snap").onclick = edit(
  (t) =>
    attach(
      t,
      selected,
      $("socket").value,
      $("add").value,
      $("mate").value,
      twist(),
    ).key,
);
$("fit").onclick = fit;
$("grid").onclick = () => {
  grid.visible = !grid.visible;
  $("grid").classList.toggle("active", grid.visible);
  draw();
};
function download(data, ext) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([data]));
  a.download = "ets-" + s.name + "-L" + s.c.lod + "." + ext;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
}
$("save").onclick = () => download(JSON.stringify(s, null, 2), "json");
$("file").onchange = guard(async () => {
  const file = $("file").files[0];
  $("file").value = "";
  if (file) {
    const input = JSON.parse(await file.text());
    load(
      input.type === "gis"
        ? gisCity(input.dem || input.id, input.settings)
        : input,
    );
  }
});
$("open").onclick = () => $("file").click();
for (let id of ["export", "manifest"])
  $(id).onclick = guard(async () => {
    const scene = s,
      model = compile(scene, false),
      fmt = $("format").value.toLowerCase();
    try {
      if (model.errors.length)
        throw Error("오류 수정 후 내보내세요. " + model.errors[0]);
      let bytes = await encode(model, fmt === "glb");
      download(
        id === "export"
          ? bytes
          : JSON.stringify(await manifest(scene, model, bytes), null, 2),
        id === "export" ? fmt : "manifest.json",
      );
    } finally {
      model.dispose();
    }
  });
let start;
renderer.domElement.addEventListener(
  "pointerdown",
  (e) => (start = [e.clientX, e.clientY]),
);
renderer.domElement.addEventListener("pointerup", (e) => {
  if (
    !start ||
    e.button ||
    Math.hypot(e.clientX - start[0], e.clientY - start[1]) > 4
  )
    return;
  const r = main.getBoundingClientRect(),
    ray = new T.Raycaster();
  ray.setFromCamera(
    {
      x: (2 * (e.clientX - r.left)) / r.width - 1,
      y: 1 - (2 * (e.clientY - r.top)) / r.height,
    },
    camera,
  );
  let hit = ray.intersectObjects(m.root.children)[0];
  if (hit && hit.object.userData.keys[hit.instanceId] !== "site") {
    selected = hit.object.userData.keys[hit.instanceId];
    updateSelection();
  }
});
window.onkeydown = (e) => {
  if (["INPUT", "SELECT"].includes(e.target.tagName)) return;
  if ((e.ctrlKey || e.metaKey) && ["z", "y"].includes(e.key.toLowerCase())) {
    e.preventDefault();
    $(e.shiftKey || e.key.toLowerCase() === "y" ? "redo" : "undo").click();
    return;
  }
  if (e.key === "Delete") $("del").click();
  if (e.key === "f") fit();
  if (e.key === "r") $("turn").click();
  if (["1", "2", "3"].includes(e.key)) {
    $("lod").value = Number(e.key) - 1;
    $("lod").onchange();
  }
};
tab(0);
load(assembly("discovery"), true, null, false);
