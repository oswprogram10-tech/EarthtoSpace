import { sites } from "./gis.js";
import { gisCity } from "./scenes.js";
import { png } from "./atlas.js";
import { write, csv } from "./node-io.js";
import { ground, space, palettes, theme } from "./kit.js";
import {
  recipes,
  inclined,
  assembly,
  district,
  growth,
  single,
  eras,
  stages,
} from "./scenes.js";
import { compile, manifest, encode } from "./model.js";
import validator from "gltf-validator";
import { performance as perf } from "node:perf_hooks";
const root = "out/",
  review = root + "review/";
let assets = [],
  timings = [],
  quality = [],
  lod = [],
  variants = [],
  samples = {};
function catalog(lib, name) {
  csv(
    review + name + "_MODULE_CATALOG.csv",
    Object.values(lib).map((m) => ({
      module_id: "ets.visual.module." + m.id,
      label: m.label,
      family: m.group,
      era_candidate_min: m.min,
      compatible_building_id: m.building,
      sockets: m.sockets?.map((s) => s.id).join(" "),
    })),
  );
}
catalog(ground, "GROUND");
catalog(space, "SPACE");
async function output(make, module = false) {
  let start = perf.now(),
    s = make(),
    assembly_ms = perf.now() - start;
  const dir = s.family === "city" ? "city_samples" : s.family + "_assets";
  const path = dir + "/" + (module ? "modules/" : "models/") + s.name;
  if (!module) samples[s.name] = s;
  write(root + path + ".json", s);
  for (let i = 0; i < 3; i++) {
    s.c = { ...s.c, lod: i };
    const file = path + ".L" + i + ".glb";
    start = perf.now();
    const m = compile(s, false),
      generation_ms = perf.now() - start;
    if (m.errors.length) throw Error(file + " " + m.errors);
    start = perf.now();
    const data = await encode(m);
    let export_ms = perf.now() - start;
    let result = await validator.validateBytes(data, { maxIssues: 10 });
    let row = {
      file,
      errors: result.issues.numErrors,
      warnings: result.issues.numWarnings,
    };
    if (row.errors) {
      console.error(result.issues);
      throw Error(file);
    }
    quality.push(row);
    write(root + file, data);
    let a = await manifest(s, m, data);
    a.file = file;
    assets.push(a);
    timings.push({
      file,
      assembly_ms,
      generation_ms,
      export_ms,
      rss_bytes: process.memoryUsage().rss,
      mesh_bytes: m.memory,
      texture_bytes: png.length,
      glb_bytes: data.length,
      instances: s.nodes.length,
      unique_meshes: m.cache.size,
    });
    lod.push({ file, level: i, triangles: m.triangles, bytes: data.length });
    m.dispose();
  }
  s.c.lod = 0;
}
for (let lib of [ground, space])
  for (let m of Object.values(lib))
    await output(() => single(m.id, { era: m.min }), true);
for (let e = 1; e <= 6; e++) {
  await output(() => district(e));
  variants.push({
    era: e,
    theme: e >= 5 ? "Role mix" : theme(e),
    label: eras[e - 1][0],
    set: eras[e - 1][1],
  });
}
for (let k in recipes) await output(() => assembly(k));
await output(inclined);
for (let i = 1; i <= 7; i++) await output(() => growth(i));
for (let k of Object.keys(sites)) await output(() => gisCity(k));
write(review + "SAMPLE_ASSEMBLIES.json", samples);
write(review + "ASSET_MANIFEST.json", assets);
csv(review + "ERA_BUILDING_VARIANTS.csv", variants);
csv(review + "GENERATION_BENCHMARK.csv", timings);
csv(review + "QUALITY_TEST_RESULTS.csv", quality);
csv(review + "LOD_COMPARISON.csv", lod);
csv(
  review + "CITY_GROWTH.csv",
  stages.map((stage, i) => {
    let s = samples["growth" + (i + 1)];
    return {
      stage,
      seed: s.c.seed,
      total: s.nodes.length,
      buildings: s.nodes.filter(
        (n) => n.zone && !["road", "rail"].includes(n.zone),
      ).length,
      rejected_slope: s.cells.filter((t) => t.zone === "steep").length,
    };
  }),
);
for (let d of ["ground_assets", "space_assets", "city_samples"]) {
  write(
    root + d + "/manifest.json",
    assets.filter((a) => a.file.startsWith(d + "/")),
  );
  write(root + d + "/atlas.png", png);
  write(root + d + "/materials.json", {
    slots: [
      "wall",
      "clay",
      "structure",
      "glass",
      "accent",
      "field",
      "water",
      "metal",
      "light",
    ],
    palettes,
  });
}
console.log({
  ground: Object.keys(ground).length,
  space: Object.keys(space).length,
  files: assets.length,
  errors: quality.reduce((a, b) => a + b.errors, 0),
  warnings: quality.reduce((a, b) => a + b.warnings, 0),
});
