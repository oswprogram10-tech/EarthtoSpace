import * as T from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
const W = 720,
  H = 480;
const renderer = new T.WebGLRenderer({
  alpha: true,
  antialias: true,
  preserveDrawingBuffer: true,
});
renderer.setSize(W, H);
const gl = renderer.getContext(),
  loader = new GLTFLoader();
const camera = new T.PerspectiveCamera(35, W / H, 0.03, 4000),
  world = new T.Scene();
const key = new T.DirectionalLight(0xfff6de, 2.28),
  rim = new T.DirectionalLight(0xb9d7ff, 1.69);
key.position.set(6, 10, 5);
rim.position.set(-6, 4, -7);
world.add(new T.HemisphereLight(0xffffff, 0xc1cbe2, 1.44), key, rim);
const byId = (id) => document.getElementById(id);
let models, masks;
window.prepare = async (id, title, family) => {
  models = await Promise.all(
    ["old", "new"].flatMap((side) =>
      [0, 2].map(
        async (lod) =>
          (await loader.loadAsync(side + "/" + id + ".L" + lod + ".glb")).scene,
      ),
    ),
  );
  const bounds = new T.Box3();
  for (const m of models) bounds.expandByObject(m, true);
  const v = new T.Vector3(),
    size = bounds.getSize(v.clone()),
    center = bounds.getCenter(v.clone());
  const dist =
    Math.max(size.y, size.z * 0.86, size.x / camera.aspect) * 2.22 +
    size.length() * 0.23;
  camera.position
    .copy(center)
    .addScaledVector(
      (family === "city"
        ? v.set(0.43, 1.1, 1.1)
        : family === "space"
          ? v.set(0.56, 0.52, 1)
          : v.set(0.62, 0.51, 1)
      ).normalize(),
      dist,
    );
  camera.lookAt(center);
  camera.near = dist / 100;
  camera.updateProjectionMatrix();
  masks = [];
  byId("title").textContent = title;
  return {
    position: camera.position.toArray(),
    center: center.toArray(),
    near: camera.near,
  };
};
window.capturePair = async (lod) => {
  byId("lod").textContent = "LOD " + lod;
  let results = [];
  for (let i = 0; i < 2; i++) {
    const m = models[2 * i + lod / 2];
    world.add(m);
    renderer.render(world, camera);
    const pixels = new Uint8Array(W * H * 4);
    gl.readPixels(0, 0, W, H, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
    let mask = pixels.filter((x, j) => j % 4 === 3).map((x) => +(x >= 128));
    let union = 0,
      both = 0;
    if (!lod) masks.push(mask);
    for (let j = 0; j < mask.length; j++) {
      union += mask[j] | masks[i][j];
      both += mask[j] & masks[i][j];
    }
    if (!both || gl.isContextLost()) throw Error("Empty render");
    const triangles = renderer.info.render.triangles;
    results.push({ triangles, iou: both / union });
    byId("tris" + i).textContent =
      triangles.toLocaleString("en-US") + " triangles";
    const img = byId("view" + i);
    img.src = renderer.domElement.toDataURL();
    await img.decode();
    world.remove(m);
  }
  if (lod)
    for (let obj of models)
      obj.traverse((o) => {
        if (o.isMesh) {
          o.geometry.dispose();
          o.material.map?.dispose();
          o.material.dispose();
        }
      });
  return results;
};

// Additional single views are for transport inspection, outside the paired IoU test.
window.detail = async (file, center, delta) => {
  const m = (await loader.loadAsync(file)).scene;
  const target = new T.Vector3(...center);
  m.traverse((o) => {
    if (o.isMesh) o.frustumCulled = false;
  });
  camera.position.copy(target).add(new T.Vector3(...delta));
  camera.near = 0.05;
  camera.lookAt(target);
  camera.updateProjectionMatrix();
  renderer.setSize(1440, 960);
  world.background = new T.Color(0xd2dfdf);
  world.add(m);
  renderer.render(world, camera);
  document.body.style.cssText = "margin:0;padding:0";
  document.body.replaceChildren(renderer.domElement);
  world.remove(m);
  m.traverse((o) => {
    if (o.isMesh) {
      o.geometry.dispose();
      o.material.map?.dispose();
      o.material.dispose();
    }
  });
  return renderer.info.render.triangles;
};
