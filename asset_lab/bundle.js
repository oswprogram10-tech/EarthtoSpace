import { build } from "esbuild";
import fs from "node:fs";
await build({
  entryPoints: ["app.js"],
  outfile: "dist/lab.js",
  bundle: true,
  minify: true,
  legalComments: "inline",
});
for (let file of ["index.html", "start.bat", "README.md"])
  fs.copyFileSync(file, "dist/" + file);
fs.copyFileSync(
  new URL("../LICENSE", import.meta.resolve("three")),
  "dist/THREE-LICENSE.txt",
);
