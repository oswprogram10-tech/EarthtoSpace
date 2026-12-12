import { build } from "esbuild";
import fs from "node:fs";
await build({
  entryPoints: ["app.js"],
  outfile: "dist/lab.js",
  bundle: true,
  minify: true,
  legalComments: "inline",
});
for (let file of ["index.html", "start.bat", "README.md", "gis-example.json"])
  fs.copyFileSync(file, "dist/" + file);
fs.copyFileSync(
  new URL("../LICENSE", import.meta.resolve("three")),
  "dist/THREE-LICENSE.txt",
);
await build({
  entryPoints: ["benchmark.js"],
  outfile: "dist/gpu.js",
  bundle: true,
  minify: true,
  legalComments: "inline",
});
fs.copyFileSync("gpu.html", "dist/gpu.html");
fs.copyFileSync("terrain/ATTRIBUTION.md", "dist/DEM-ATTRIBUTION.md");
