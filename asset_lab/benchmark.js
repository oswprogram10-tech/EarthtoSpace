import * as T from "three";
import { V } from "./kit.js";
import { scene, node, assembly, growth } from "./scenes.js";
import { compile } from "./model.js";
const renderer = new T.WebGLRenderer({ antialias: true });
renderer.setSize(800, 500);
document.body.append(renderer.domElement);
const gl = renderer.getContext(),
  ext = gl.getExtension("WEBGL_debug_renderer_info");
const device = ext
  ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)
  : gl.getParameter(gl.RENDERER);
const camera = new T.PerspectiveCamera(38, 1.6, 0.1, 5000),
  stage = new T.Scene();
stage.add(
  new T.HemisphereLight(0xffffff, 0xc4cee4, 2),
  new T.DirectionalLight(0xffffde, 2),
);
function build(kind, lod) {
  if (kind === "station" || kind === "ship")
    return assembly(kind === "ship" ? "crew" : "yard", { lod });
  let s = scene("test", "benchmark", { lod });
  if (kind === "cities") {
    for (let j = 0; j < 3; j++)
      for (let n of growth(4, { seed: 333 + j, lod }).nodes) {
        n.pos[0] += 240 * j;
        n.key = j + "-" + n.key;
        s.nodes.push(n);
      }
  } else
    for (let i = 0; i < kind; i++)
      s.nodes.push(
        node(
          String(i),
          "house",
          (i % Math.ceil(Math.sqrt(kind))) * 12,
          0,
          Math.floor(i / Math.ceil(Math.sqrt(kind))) * 12,
        ),
      );
  return s;
}
async function measure(kind, lod) {
  let t = performance.now(),
    s = build(kind, lod),
    assembly_ms = performance.now() - t;
  t = performance.now();
  let m = compile(s),
    generate_ms = performance.now() - t;
  stage.add(m.root);
  let c = m.bounds.getCenter(V()),
    r = m.bounds.getSize(V()).length();
  let samples = [];
  for (let i = -4; i < 40; i++) {
    await new Promise(requestAnimationFrame);
    let start = performance.now();
    camera.position.copy(c).addScaledVector(V(0.46 + i * 0.002, 1.2, 1.1), r);
    camera.lookAt(c);
    renderer.render(stage, camera);
    gl.readPixels(400, 250, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
    if (i >= 0) samples.push(performance.now() - start);
  }
  const info = renderer.info.render;
  let mean = samples.reduce((a, b) => a + b, 0) / samples.length;
  samples.sort((a, b) => a - b);
  let result = {
    kind,
    lod,
    device,
    instances: s.nodes.length,
    assembly_ms,
    generate_ms,
    mesh_bytes: m.memory,
    triangles: info.triangles,
    draw_calls: info.calls,
    frames: samples.length,
    mean_ms: mean,
    p95_ms: samples[37],
    p99_ms: samples[39],
    fps_sync: 1000 / mean,
    VRAM: "N/A",
    context_lost: gl.isContextLost(),
  };
  stage.remove(m.root);
  m.dispose();
  result.live_geometries = renderer.info.memory.geometries;
  return result;
}
window.runBench = async () => {
  let rows = [];
  for (let pair of [
    [1, 0],
    [100, 0],
    [1000, 1],
    [10000, 2],
    ["ship", 0],
    ["station", 0],
    ["cities", 1],
    ["station", 2],
    ["station", 1],
    ["station", 0],
  ]) {
    let row = await measure(...pair);
    console.log(JSON.stringify(row));
    rows.push(row);
  }
  return rows;
};
