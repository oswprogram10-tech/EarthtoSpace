// Optional cross-check with the Khronos glTF-Validator (npm package "gltf-validator", Apache-2.0). Developer tool
// only: the game, its installer and the Python checks never need Node or this package. Offline: the package is
// installed by the developer somewhere outside the repository and named here; nothing is downloaded by this script.
//
//   node tools/khronos_gltf_validate.mjs <folder holding node_modules/gltf-validator> <file.glb> [...]
//
// Prints one JSON line per file: {"file": <name only>, "errors": n, "codes": [...]}. Exit code 0 when it ran.
import { readFileSync } from "node:fs";
import { basename, join } from "node:path";
import { createRequire } from "node:module";

const [dir, ...files] = process.argv.slice(2);
if (!dir || !files.length) {
  console.error("usage: node tools/khronos_gltf_validate.mjs <validator folder> <file.glb> [...]");
  process.exit(2);
}
const validator = createRequire(join(dir, "package.json"))("gltf-validator");
for (const f of files) {
  const report = await validator.validateBytes(new Uint8Array(readFileSync(f)), {
    maxIssues: 50,
    externalResourceFunction: () => Promise.reject(new Error("external resources are not read")),
  });
  const codes = [...new Set(report.issues.messages.filter((m) => m.severity === 0).map((m) => m.code))];
  console.log(JSON.stringify({ file: basename(f), errors: report.issues.numErrors, codes }));
}
