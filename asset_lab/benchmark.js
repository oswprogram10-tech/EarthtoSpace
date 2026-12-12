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
const software =
  /swiftshader|llvmpipe|lavapipe|software|warp|basic render/i.test(device);
const backend = software
  ? "software"
  : ext && /NVIDIA|AMD|Intel|Apple|GeForce|Radeon|Adreno|Mali/i.test(device)
    ? "hardware-reported"
    : "unknown";
window.renderBackend = backend;
const timer = gl.getExtension("EXT_disjoint_timer_query_webgl2");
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
  let samples = [],
    gpu = [],
    pending = [];
  for (let i = -4; i < 40; i++) {
    await new Promise(requestAnimationFrame);
    let query = timer && i >= 0 ? gl.createQuery() : null;
    let start = performance.now();
    camera.position.copy(c).addScaledVector(V(0.46 + i * 0.002, 1.2, 1.1), r);
    camera.lookAt(c);
    if (query) gl.beginQuery(timer.TIME_ELAPSED_EXT, query);
    renderer.render(stage, camera);
    if (query) {
      gl.endQuery(timer.TIME_ELAPSED_EXT);
      pending.push(query);
    }

    gl.readPixels(400, 250, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
    if (i >= 0) samples.push(performance.now() - start);
  }
  if (timer) {
    for (let i = 0; i < 10 && pending.length; i++) {
      await new Promise(requestAnimationFrame);
      if (gl.getParameter(timer.GPU_DISJOINT_EXT)) {
        gpu = [];
        break;
      }
      while (
        pending.length &&
        gl.getQueryParameter(pending[0], gl.QUERY_RESULT_AVAILABLE)
      ) {
        const q = pending.shift();
        gpu.push(gl.getQueryParameter(q, gl.QUERY_RESULT) / 1e6);
        gl.deleteQuery(q);
      }
    }
    pending.forEach((q) => gl.deleteQuery(q));
  }
  const info = renderer.info.render;
  let mean = samples.reduce((a, b) => a + b, 0) / samples.length;
  samples.sort((a, b) => a - b);
  let result = {
    kind,
    lod,
    device,
    backend,
    gpu_samples: gpu.length,
    query_ms: gpu.length ? gpu.reduce((a, b) => a + b, 0) / gpu.length : "N/A",
    texture_bytes: 48 * 48 * 4,
    instance_matrix_bytes: s.nodes.length * 64,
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
  result.live_textures = renderer.info.memory.textures;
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
    if (document.getElementById("progress"))
      document.getElementById("progress").textContent +=
        pair.join(" · LOD ") +
        "   " +
        row.mean_ms.toFixed(2) +
        " ms    " +
        row.fps_sync.toFixed(2) +
        " FPS    " +
        row.draw_calls +
        " calls\n";
  }
  return rows;
};

const run = document.getElementById("run");
if (run) {
  document.getElementById("device").textContent = device + " · " + backend;
  const save = document.getElementById("report"),
    progress = document.getElementById("progress");
  run.onclick = async () => {
    run.disabled = save.disabled = true;
    progress.textContent = "";
    try {
      const rows = await window.runBench();
      if (rows.some((r) => r.context_lost)) throw Error("WebGL context lost");
      save.disabled = false;
      save.onclick = () => {
        const link = document.createElement("a");
        link.href = URL.createObjectURL(
          new Blob(
            [JSON.stringify({ browser: navigator.userAgent, rows }, null, 2)],
            { type: "application/json" },
          ),
        );
        link.download = "ets-gpu.json";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 2000);
      };
    } catch (e) {
      progress.textContent += e.message;
    } finally {
      run.disabled = false;
    }
  };
}
