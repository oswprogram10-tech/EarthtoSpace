import { gisCity } from "./scenes.js";
import { readFileSync } from "node:fs";
import { single, city, district, recipes, assembly } from "./scenes.js";
import { compile, manifest, encode } from "./model.js";
import { write } from "./node-io.js";
const [input, target = "out/custom"] = process.argv.slice(2);
if (!input) throw Error("node generate.js recipe.json [output_directory]");
const spec = JSON.parse(readFileSync(input, "utf8")),
  c = spec.settings || {};
function make() {
  if (spec.format === "ets.visual/1") return spec;
  if (spec.type === "gis") return gisCity(spec.dem || spec.id, c);
  if (spec.type === "city") return city(c);
  if (spec.type === "district") return district(c.era || 4, c);
  if (spec.type === "assembly" && Object.hasOwn(recipes, spec.id))
    return assembly(spec.id, c);
  if (spec.type === "module" && typeof spec.id === "string")
    return single(spec.id, c);
  throw Error("Unknown recipe");
}
const s = make();
write(target + "/scene.json", s);
for (let lod = 0; lod < 3; lod++) {
  s.c = { ...s.c, lod };
  const m = compile(s, false);
  if (m.errors.length) throw Error(m.errors.join("\n"));
  for (let binary of [true, false]) {
    const file = target + "/model.L" + lod + (binary ? ".glb" : ".gltf"),
      data = await encode(m, binary);
    write(file, data);
    write(file + ".manifest.json", await manifest(s, m, data));
  }
  m.dispose();
}
