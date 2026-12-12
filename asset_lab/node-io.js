// GLTFExporter only needs these two FileReader operations for texture-free scenes.
globalThis.FileReader = class {
  async readAsArrayBuffer(blob) {
    this.result = await blob.arrayBuffer();
    this.onloadend();
  }
  async readAsDataURL(blob) {
    this.result =
      "data:" +
      blob.type +
      ";base64," +
      Buffer.from(await blob.arrayBuffer()).toString("base64");
    this.onloadend();
  }
};
import fs from "node:fs";
export function write(file, data) {
  fs.mkdirSync(file.slice(0, file.lastIndexOf("/")), { recursive: true });
  fs.writeFileSync(
    file,
    typeof data === "string" || data instanceof Uint8Array
      ? data
      : JSON.stringify(data, null, 2),
  );
}
export function csv(file, rows) {
  let keys = Object.keys(rows[0]);
  write(
    file,
    "\ufeff" +
      [keys, ...rows.map((r) => keys.map((k) => r[k]))]
        .map((a) =>
          a
            .map((x) => '"' + String(x ?? "").replaceAll('"', '""') + '"')
            .join(","),
        )
        .join("\n") +
      "\n",
  );
}
